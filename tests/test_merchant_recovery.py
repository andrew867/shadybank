import asyncio
import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from aiohttp import ClientConnectionError, web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_merchant_instruments as existing
from merchant_api import MerchantAPI
from merchant_recovery import expire_scoped_holds
from merchant_service import MerchantService


class MerchantRecoveryConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_release_is_disabled_by_default_and_authentication_precedes_recovery(self):
        for enabled, supplied, expected in (('0', existing.KEY, 503), ('1', 'wrong', 401)):
            app = web.Application()
            with patch.dict(os.environ, {'SHADYBANK_MERCHANT_SERVICE_KEY': existing.KEY,
                    'SHADYBANK_MEMBER_SERVICE_KEY': '', 'SHADYBANK_MERCHANT_ACCOUNT_ID': '1',
                    'SHADYBANK_MERCHANT_HOLD_RECOVERY_ENABLED': enabled}):
                MerchantAPI(SimpleNamespace(_app=app))
            async with TestClient(TestServer(app)) as client:
                response = await client.post('/api/merchant/release', json={},
                    headers={'X-Shadybank-Merchant-Key': supplied})
                self.assertEqual(response.status, expected)


@unittest.skipUnless(os.getenv('SHADYBANK_TEST_DSN'), 'Dedicated PostgreSQL DSN required')
class MerchantRecoveryPostgresTests(unittest.IsolatedAsyncioTestCase):
    cleanup_database = existing.MerchantPostgresTests.cleanup_database
    authorize = existing.MerchantPostgresTests.authorize
    capture = existing.MerchantPostgresTests.capture
    report = existing.MerchantPostgresTests.report
    balances = existing.MerchantPostgresTests.balances

    async def asyncSetUp(self):
        await existing.MerchantPostgresTests.asyncSetUp(self)
        self.addAsyncCleanup(self.client.close)
        await self.client.close()
        self.client = await self.make_client()

    async def make_client(self, middleware=None, merchant=None, enabled='1'):
        app = web.Application(middlewares=[] if middleware is None else [middleware])
        with patch.dict(os.environ, {'SHADYBANK_MERCHANT_SERVICE_KEY': existing.KEY,
                'SHADYBANK_MERCHANT_ACCOUNT_ID': str(merchant or self.merchant),
                'SHADYBANK_MERCHANT_CAPTURE_ENABLED': '1', 'SHADYBANK_MERCHANT_TERMINAL_REPORTS_ENABLED': '1',
                'SHADYBANK_MERCHANT_HOLD_RECOVERY_ENABLED': enabled, 'SHADYBANK_MEMBER_SERVICE_KEY': ''}):
            MerchantAPI(SimpleNamespace(_app=app, _psql_pool=self.pool, _redis_pool=existing.Redis()))
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def release(self, request_id, release_id=None, amount='12.50', reason='unanswered', client=None):
        return await (client or self.client).post('/api/merchant/release', json={
            'request_id': str(request_id), 'release_id': str(release_id or uuid4()), 'amount': amount, 'reason': reason},
            headers={'X-Shadybank-Merchant-Key': existing.KEY})

    async def expire(self, code):
        # Deliberately expired fixture, not a claim of a 24-hour wall-clock test.
        await self.pool.execute("UPDATE authorizations SET expires=NOW()-INTERVAL '1 second' WHERE auth_code=$1", code)

    def runtime_environment(self):
        dsn = os.environ['SHADYBANK_TEST_DSN']
        dsn += ('&' if '?' in dsn else '?') + 'search_path=' + self.schema
        return {'SHADYBANK_DATABASE_URL': dsn,
            'SHADYBANK_REDIS_URL': os.environ.get('SHADYBANK_TEST_REDIS_URL', 'redis://127.0.0.1:6379/15'),
            'SHADYBANK_MERCHANT_SERVICE_KEY': existing.KEY, 'SHADYBANK_MEMBER_SERVICE_KEY': '',
            'SHADYBANK_MERCHANT_ACCOUNT_ID': str(self.merchant),
            'SHADYBANK_MERCHANT_HOLD_RECOVERY_ENABLED': '1', 'SHADYBANK_MERCHANT_HOLD_EXPIRY_INTERVAL_SECONDS': '1'}

    async def test_missing_migration_and_invalid_merchant_refuse_startup(self):
        env = self.runtime_environment()
        await self.pool.execute('DROP TABLE merchant_hold_recovery_events')
        with patch.dict(os.environ, env):
            service = MerchantService()
            with self.assertRaisesRegex(RuntimeError, 'migration'):
                await service.start(service._app)
        self.assertTrue(service._psql_pool.is_closing())
        env['SHADYBANK_MERCHANT_ACCOUNT_ID'] = str(self.member)
        with patch.dict(os.environ, env):
            service = MerchantService()
            with self.assertRaisesRegex(RuntimeError, 'merchant account'):
                await service.start(service._app)
        self.assertTrue(service._psql_pool.is_closing())

    async def test_invalid_expiry_interval_refuses_startup_before_opening_database(self):
        for interval in ('0', '-1', '3601', 'one'):
            env = self.runtime_environment() | {'SHADYBANK_MERCHANT_HOLD_EXPIRY_INTERVAL_SECONDS': interval}
            with patch.dict(os.environ, env):
                service = MerchantService()
                with self.assertRaisesRegex(RuntimeError, 'interval'):
                    await service.start(service._app)
            self.assertIsNone(service._psql_pool)

    async def test_release_lost_http_response_replays_once_after_service_restart(self):
        request, release = uuid4(), uuid4()
        self.assertEqual((await (await self.authorize(request_id=request)).json())['status'], 'approved')
        fired = []

        @web.middleware
        async def drop_response(req, handler):
            response = await handler(req)
            if req.path == '/api/merchant/release' and response.status == 200 and not fired:
                fired.append(True)
                req.transport.abort()
            return response

        lossy = await self.make_client(drop_response)
        with self.assertRaises(ClientConnectionError):
            await self.release(request, release, client=lossy)
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('100')))
        self.assertEqual(len(fired), 1)
        await lossy.close()
        restarted = await self.make_client()
        receipt = await (await self.release(request, release, client=restarted)).json()
        self.assertEqual(receipt, {'status': 'released', 'release_id': str(release), 'reservation_status': 'voided'})
        repeats = await asyncio.gather(*(self.release(request, release, client=restarted) for _ in range(8)))
        self.assertTrue(all(response.status == 200 for response in repeats))
        self.assertTrue(all(value == receipt for value in [await response.json() for response in repeats]))
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('100')))
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_release_requests'), 1)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_hold_recovery_events'), 1)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM transactions'), 0)

    async def test_expired_fixture_capture_refusal_then_atomic_expiry_restores_once(self):
        request = uuid4()
        approved = await (await self.authorize(request_id=request)).json()
        await self.expire(approved['authorization_code'])
        self.assertEqual((await self.capture(request, uuid4())).status, 409)
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('87.50')))
        # This held available balance is the pre-existing recovery gap.
        first, second = await asyncio.gather(expire_scoped_holds(self.pool, self.merchant),
                                             expire_scoped_holds(self.pool, self.merchant))
        self.assertEqual(first + second, 1)
        self.assertEqual(await expire_scoped_holds(self.pool, self.merchant), 0)
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('100')))
        release = uuid4()
        receipt = await (await self.release(request, release)).json()
        self.assertEqual(receipt['reservation_status'], 'expired')
        self.assertEqual(await (await self.release(request, release)).json(), receipt)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_hold_recovery_events'), 1)

    async def test_scope_amount_identifiers_and_changed_retry_reject_without_release(self):
        request, release = uuid4(), uuid4()
        await self.authorize(request_id=request)
        other = await self.make_client(merchant=self.other_merchant)
        self.assertEqual((await self.release(request, release, client=other)).status, 404)
        self.assertEqual((await self.release(uuid4(), release)).status, 404)
        for amount in ('0.00', '-1.00', '12.5', 12.50):
            self.assertEqual((await self.release(request, release, amount=amount)).status, 400)
        self.assertEqual((await self.release(request, release, amount='12.49')).status, 403)
        self.assertEqual((await self.release(request, request)).status, 400)
        self.assertEqual((await self.release(request, release, reason='missing_cdr')).status, 400)
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('87.50')))
        self.assertEqual((await self.release(request, release)).status, 200)
        self.assertEqual((await self.release(request, uuid4())).status, 409)
        self.assertEqual((await self.release(request, release, reason='failed')).status, 409)
        second = uuid4()
        await self.authorize(request_id=second)
        before = await self.balances()
        self.assertEqual((await self.release(second, release)).status, 409)
        self.assertEqual(await self.balances(), before)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_release_requests'), 1)

    async def test_release_and_expiry_race_releases_once_and_preserves_late_report(self):
        request, release, report, settlement = uuid4(), uuid4(), uuid4(), uuid4()
        approved = await (await self.authorize(request_id=request)).json()
        await self.expire(approved['authorization_code'])
        response, count = await asyncio.gather(self.release(request, release),
                                              expire_scoped_holds(self.pool, self.merchant))
        self.assertEqual(response.status, 200)
        self.assertIn(count, (0, 1))
        self.assertEqual((await response.json())['reservation_status'], 'expired')
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('100')))
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_hold_recovery_events'), 1)
        self.assertEqual(await (await self.report(report, request, settlement)).json(),
                         {'status': 'unresolved', 'report_id': str(report)})
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM transactions'), 0)

    async def test_migration_is_repeatable_and_preserves_existing_rows(self):
        request = uuid4()
        await self.authorize(request_id=request)
        before = await self.balances()
        migration = (Path(__file__).resolve().parents[1] / 'srv/data/merchant-hold-recovery.sql').read_text()
        await self.pool.execute(migration)
        await self.pool.execute(migration)
        self.assertEqual(await self.balances(), before)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM authorizations'), 1)
    async def test_capture_release_races_have_one_legal_final_state(self):
        for _ in range(10):
            request, settlement, release = uuid4(), uuid4(), uuid4()
            await self.authorize(request_id=request, amount='1.00')
            before = await self.balances()
            captured, released = await asyncio.gather(self.capture(request, settlement, '1.00'),
                                                     self.release(request, release, '1.00'))
            self.assertEqual(sorted((captured.status, released.status)), [200, 409])
            after = await self.balances()
            if captured.status == 200:
                self.assertEqual(after, (before[0] - Decimal('1'), before[1]))
                self.assertEqual((await self.release(request, release, '1.00')).status, 409)
            else:
                self.assertEqual(after, (before[0], before[1] + Decimal('1')))
                self.assertEqual((await self.capture(request, settlement, '1.00')).status, 409)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_capture_requests') +
                         await self.pool.fetchval('SELECT count(*) FROM merchant_hold_recovery_events'), 10)

    async def test_automatic_worker_and_restart_preserve_unexpired_other_merchant_and_reports(self):
        overdue, pending = uuid4(), uuid4()
        approved = await (await self.authorize(request_id=overdue, amount='1.00')).json()
        await self.authorize(request_id=pending, amount='2.00')
        report, settlement = uuid4(), uuid4()
        await self.report(report, overdue, settlement, '1.00')
        await self.expire(approved['authorization_code'])
        await self.pool.execute("INSERT INTO authorizations(pan,auth_code,debit_account,credit_account,authorized_debit_amount,expires) "
            "VALUES('************0001','999999',$1,$2,3,NOW()-INTERVAL '1 second')", self.member, self.other_merchant)
        await self.pool.execute('UPDATE accounts SET available=available-3 WHERE id=$1', self.member)
        dsn = os.environ['SHADYBANK_TEST_DSN']
        dsn += ('&' if '?' in dsn else '?') + 'search_path=' + self.schema
        env = {'SHADYBANK_DATABASE_URL': dsn,
            'SHADYBANK_REDIS_URL': os.environ.get('SHADYBANK_TEST_REDIS_URL', 'redis://127.0.0.1:6379/15'),
            'SHADYBANK_MERCHANT_SERVICE_KEY': existing.KEY, 'SHADYBANK_MEMBER_SERVICE_KEY': '',
            'SHADYBANK_MERCHANT_ACCOUNT_ID': str(self.merchant),
            'SHADYBANK_MERCHANT_HOLD_RECOVERY_ENABLED': '1', 'SHADYBANK_MERCHANT_HOLD_EXPIRY_INTERVAL_SECONDS': '1'}
        for _ in range(2):
            with patch.dict(os.environ, env): service = MerchantService()
            # Startup reads database/Redis configuration while its context is active.
            with patch.dict(os.environ, env):
                async with TestClient(TestServer(service._app)) as client:
                    for attempt in range(30):
                        if await self.pool.fetchval("SELECT status FROM authorizations WHERE auth_code=$1", approved['authorization_code']) == 'expired':
                            break
                        await asyncio.sleep(.1)
                    self.assertEqual((await client.get('/health')).status, 200)
            self.assertEqual(await self.balances(), (Decimal('100'), Decimal('95')))
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM merchant_hold_recovery_events'), 1)
        self.assertEqual(await self.pool.fetchval("SELECT status FROM authorizations WHERE auth_code='999999'"), 'pending')
        self.assertEqual((await self.capture(overdue, settlement, '1.00')).status, 409)
        self.assertEqual((await (await self.report(report, overdue, settlement, '1.00')).json())['status'], 'unresolved')
        migration = (Path(__file__).resolve().parents[1] / 'srv/data/merchant-hold-recovery.sql').read_text()
        await self.pool.execute(migration)
        await self.pool.execute(migration)
        self.assertEqual(await self.balances(), (Decimal('100'), Decimal('95')))

