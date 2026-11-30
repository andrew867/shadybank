"""Real HTTP portal, PostgreSQL and Redis acceptance using disposable accounts."""

import asyncio
import os
import re
import secrets
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from uuid import uuid4
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import asyncpg
import pyotp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from apiserver import ShadyBucksAPIDaemon
from frontend import ShadyBucksFrontEndDaemon
from merchant_api import MerchantAPI, instrument_digest
from provision_totp import create_virtual_account, enroll_totp
from demo_seed import seed_demo, rotate_demo_login, write_receipts


@unittest.skipUnless(os.getenv('SHADYBANK_TEST_DSN') and os.getenv('SHADYBANK_TEST_REDIS_URL'),
                     'Dedicated PostgreSQL and Redis endpoints required')
class PortalTotpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dsn = os.environ['SHADYBANK_TEST_DSN']
        self.redis_url = os.environ['SHADYBANK_TEST_REDIS_URL']
        self.schema = 'portal_test_' + uuid4().hex
        self.control = await asyncpg.connect(self.dsn)
        await self.control.execute('CREATE SCHEMA ' + self.schema)
        self.pool = await asyncpg.create_pool(self.dsn, server_settings={'search_path': self.schema})
        self.addAsyncCleanup(self.cleanup_database)
        await self.pool.execute((Path(__file__).resolve().parents[1] / 'srv/data/postgres.sql').read_text())
        await self.pool.execute("SELECT setval('accounts_id_seq', $1, false)", 10000 + secrets.randbelow(900000))
        self.receipt, self.seed_report = await seed_demo(self.pool)
        self.assertTrue(self.seed_report['created'])
        self.member = self.seed_report['account_id']
        self.card = self.receipt['portal_identifier']
        uri = self.receipt['totp_enrollment_uri']
        self.assertEqual(await self.pool.fetchval('SELECT balance FROM accounts WHERE id=$1', self.member), Decimal('20.00'))
        self.assertEqual(await self.pool.fetchval('SELECT product_type FROM cards WHERE account_id=$1', self.member), 'virtual')
        self.merchant = self.seed_report['merchant_account_id']
        card_id = await self.pool.fetchval("SELECT merchant_instrument_id FROM cards WHERE account_id=$1", self.member)
        self.instrument = secrets.token_urlsafe(32)
        await self.pool.execute('INSERT INTO merchant_instruments(token_digest,merchant_account,card_id) VALUES($1,$2,$3)',
                                instrument_digest(self.instrument), self.merchant, card_id)
        self.otp = pyotp.TOTP(parse_qs(urlparse(uri).query)['secret'][0])
        with self.assertRaises(ValueError):
            await enroll_totp(self.pool, self.member)
        self.api = ShadyBucksAPIDaemon(postgres_dsn=self.dsn,
                                      postgres_settings={'search_path': self.schema}, redis_url=self.redis_url)
        self.api_server = TestServer(self.api._app)
        await self.api_server.start_server()
        self.addAsyncCleanup(self.api_server.close)
        self.front = ShadyBucksFrontEndDaemon(api_base_url=str(self.api_server.make_url('/')), redis_url=self.redis_url)
        self.front_server = TestServer(self.front._app)
        await self.front_server.start_server()
        self.client = TestClient(self.front_server, cookie_jar=aiohttp.CookieJar(unsafe=True))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def cleanup_database(self):
        await self.pool.close()
        await self.control.execute('DROP SCHEMA ' + self.schema + ' CASCADE')
        await self.control.close()

    async def form(self, path):
        response = await self.client.get(path)
        self.assertEqual(response.status, 200)
        html = await response.text()
        return re.search(r'name="CSRF_TOKEN" value="([^"]+)"', html).group(1), html

    async def test_totp_portal_login_rotation_replay_logout_and_expired_session(self):
        csrf, _ = await self.form('/app/login')
        old_sid = self.client.session.cookie_jar.filter_cookies(self.front_server.make_url('/'))['sid'].value
        otp = self.otp.now()
        now = time.time()
        accepted = {pyotp.TOTP(self.otp.secret, interval=period).at(now + step * period)
                    for period, window in ((30, 3), (60, 2)) for step in range(-window, window + 1)}
        wrong = next(f'{value:06d}' for value in range(100) if f'{value:06d}' not in accepted)
        response = await self.client.post('/app/login', data={'CSRF_TOKEN': csrf,'pan': self.card,'otp': wrong}, allow_redirects=False)
        self.assertIn('LOG IN FAILED', await response.text())
        csrf, _ = await self.form('/app/login')
        formatted_card = ' '.join(self.card[i:i+4] for i in range(0, len(self.card), 4))
        response = await self.client.post('/app/login', data={'CSRF_TOKEN': csrf,'pan': formatted_card,'otp': otp[:3]+' '+otp[3:]}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers['Location'], '/app/account')
        self.assertIn('HttpOnly', response.headers['Set-Cookie'])
        self.assertIn('SameSite=Lax', response.headers['Set-Cookie'])
        sid = self.client.session.cookie_jar.filter_cookies(self.front_server.make_url('/'))['sid'].value
        self.assertNotEqual(sid, old_sid)
        self.assertIsNone(await self.api._redis_pool.get('sid:'+old_sid))
        token = await self.api._redis_pool.get('sid:'+sid)
        csrf, html = await self.form('/app/account')
        self.assertIn('Demo Caller', html)
        self.assertIn('Total Balance', html)
        self.assertIn('20.00', html)
        self.assertNotIn(self.card, html)
        response = await self.client.post('/app/logout', data={'CSRF_TOKEN': csrf}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertIsNone(await self.api._redis_pool.get('auth_token:'+token))
        async with aiohttp.ClientSession() as session:
            response = await session.get(self.api_server.make_url('/api/balance'), headers={'Authorization':'Bearer '+token})
            self.assertEqual(response.status, 401)
            response = await session.post(self.api_server.make_url('/api/login'), data={'pan':self.card,'otp':otp})
            self.assertEqual(response.status, 401)
            response = await session.post(self.api_server.make_url('/api/login'), data={'account_id':'invalid','otp':otp})
            self.assertEqual(response.status, 401)
        response = await self.client.get('/app/account', allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers['Location'], '/app/login')

    async def test_expired_portal_session_is_cleared(self):
        csrf, _ = await self.form('/app/login')
        response = await self.client.post('/app/login', data={'CSRF_TOKEN':csrf,'pan':self.card,'otp':self.otp.now()}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        sid = self.client.session.cookie_jar.filter_cookies(self.front_server.make_url('/'))['sid'].value
        token = await self.api._redis_pool.get('sid:'+sid)
        await self.api._redis_pool.delete('auth_token:'+token)
        response = await self.client.get('/app/account', allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers['Location'], '/app/login')
        self.assertIsNone(await self.api._redis_pool.get('sid:'+sid))
        self.assertNotIn('sid', self.client.session.cookie_jar.filter_cookies(self.front_server.make_url('/')))

    async def test_demo_seed_replay_and_credential_rotation_preserve_ledger(self):
        old_receipt, report = await seed_demo(self.pool)
        self.assertFalse(report['created'])
        self.assertTrue(old_receipt == self.receipt)
        self.assertEqual(await self.pool.fetchval('SELECT COUNT(*) FROM transactions'), 1)
        old_state = await self.pool.fetch('SELECT id,balance,available FROM accounts ORDER BY id')
        old_cards = await self.pool.fetch('SELECT account_id,merchant_instrument_id,product_type FROM cards ORDER BY account_id')
        csrf, _ = await self.form('/app/login')
        response = await self.client.post('/app/login', data={'CSRF_TOKEN':csrf,'pan':self.card,'otp':self.otp.now()}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        old_sid = self.client.session.cookie_jar.filter_cookies(self.front_server.make_url('/'))['sid'].value
        old_token = await self.api._redis_pool.get('sid:'+old_sid)
        rotation_id = uuid4()
        with tempfile.TemporaryDirectory() as directory:
            private_path = Path(directory) / 'receipts'
            write_receipts(private_path, old_receipt, report)
            new_receipt, new_report = await rotate_demo_login(self.pool, self.api._redis_pool, rotation_id)
            self.assertTrue(new_report['login_rotated'])
            self.assertTrue(new_receipt['portal_identifier'] == old_receipt['portal_identifier'])
            self.assertTrue(new_receipt['totp_enrollment_uri'] != old_receipt['totp_enrollment_uri'])
            write_receipts(private_path, new_receipt, new_report, allow_replace=True)
            retry_receipt, retry_report = await rotate_demo_login(self.pool, self.api._redis_pool, rotation_id)
            self.assertFalse(retry_report['login_rotated'])
            self.assertTrue(retry_receipt == new_receipt)
            write_receipts(private_path, retry_receipt, retry_report, allow_replace=True)
            if os.name == 'posix':
                self.assertEqual((private_path / 'private-login.json').stat().st_mode & 0o777, 0o600)
            self.assertNotIn('portal_identifier', (private_path / 'seed-report.json').read_text())
            self.assertNotIn('totp_enrollment_uri', (private_path / 'seed-report.json').read_text())
        self.assertEqual(await self.pool.fetch('SELECT id,balance,available FROM accounts ORDER BY id'), old_state)
        self.assertEqual(await self.pool.fetch('SELECT account_id,merchant_instrument_id,product_type FROM cards ORDER BY account_id'), old_cards)
        self.assertEqual(await self.pool.fetchval('SELECT COUNT(*) FROM transactions'), 1)
        self.assertEqual(await self.pool.fetchval('SELECT COUNT(*) FROM demo_login_rotations'), 1)
        current_otp = pyotp.TOTP(parse_qs(urlparse(new_receipt['totp_enrollment_uri']).query)['secret'][0])
        now = time.time()
        current_codes = {pyotp.TOTP(current_otp.secret, interval=period).at(now+step*period)
                         for period, window in ((30,2),(60,1)) for step in range(-window,window+1)}
        old_unused = next(self.otp.at(now+step*30) for step in (-1,1,-2,2)
                          if self.otp.at(now+step*30) not in current_codes)
        async with aiohttp.ClientSession() as session:
            response = await session.get(self.api_server.make_url('/api/balance'), headers={'Authorization':'Bearer '+old_token})
            self.assertEqual(response.status, 401)
            response = await session.post(self.api_server.make_url('/api/login'), data={'pan':self.card,'otp':old_unused})
            self.assertEqual(response.status, 401)
        response = await self.client.get('/app/account', allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers['Location'], '/app/login')
        csrf, _ = await self.form('/app/login')
        response = await self.client.post('/app/login', data={'CSRF_TOKEN':csrf,'pan':self.card,'otp':current_otp.now()}, allow_redirects=False)
        self.assertEqual(response.status, 302)
        _, html = await self.form('/app/account')
        self.assertIn('20.00', html)

    async def test_new_virtual_account_is_zero_balance_and_enrolled(self):
        account, _, uri = await create_virtual_account(self.pool, 'Additional demo')
        self.assertEqual(await self.pool.fetchval('SELECT balance FROM accounts WHERE id=$1', account), Decimal('0.00'))
        self.assertTrue(uri.startswith('otpauth://totp/'))
        with self.assertRaises(ValueError):
            await enroll_totp(self.pool, account)

    async def test_api_restart_preserves_session_and_otp_replay(self):
        otp = self.otp.now()
        async with aiohttp.ClientSession() as session:
            response = await session.post(self.api_server.make_url('/api/login'), data={'pan':self.card,'otp':otp})
            self.assertEqual(response.status, 201)
            token = await response.text()
        await self.api_server.close()
        restarted = ShadyBucksAPIDaemon(postgres_dsn=self.dsn,
            postgres_settings={'search_path': self.schema}, redis_url=self.redis_url)
        restarted_server = TestServer(restarted._app)
        await restarted_server.start_server()
        self.addAsyncCleanup(restarted_server.close)
        async with aiohttp.ClientSession() as session:
            response = await session.get(restarted_server.make_url('/api/balance'), headers={'Authorization':'Bearer '+token})
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())['balance'],20.0)
            response = await session.post(restarted_server.make_url('/api/login'), data={'pan':self.card,'otp':otp})
            self.assertEqual(response.status, 401)

    async def test_initial_seed_does_not_take_over_an_unmarked_database(self):
        await self.pool.execute('DELETE FROM demo_bank_seed')
        before = await self.pool.fetch('SELECT id,balance,available FROM accounts ORDER BY id')
        with self.assertRaises(ValueError):
            await seed_demo(self.pool)
        self.assertEqual(before, await self.pool.fetch('SELECT id,balance,available FROM accounts ORDER BY id'))
        self.assertEqual(await self.pool.fetchval('SELECT COUNT(*) FROM transactions'),1)

    async def post_merchant_transaction(self):
        key = secrets.token_urlsafe(32)
        app = web.Application()
        with patch.dict(os.environ, {'SHADYBANK_MERCHANT_SERVICE_KEY': key,
                 'SHADYBANK_MERCHANT_ACCOUNT_ID': str(self.merchant), 'SHADYBANK_MERCHANT_CAPTURE_ENABLED': '1',
                 'SHADYBANK_MERCHANT_TERMINAL_REPORTS_ENABLED':'1','SHADYBANK_MEMBER_SERVICE_KEY':''}):
            MerchantAPI(SimpleNamespace(_app=app, _psql_pool=self.pool, _redis_pool=self.api._redis_pool))
        async with TestClient(TestServer(app)) as client:
            headers = {'X-Shadybank-Merchant-Key': key}
            request_id, settlement_id, report_id = (str(uuid4()) for _ in range(3))
            authorization = {'instrument_token':self.instrument,'amount':'5.00','request_id':request_id}
            response = await client.post('/api/merchant/authorize',json=authorization,headers=headers)
            self.assertEqual((await response.json())['status'],'approved')
            self.assertEqual(await self.pool.fetchval('SELECT available FROM accounts WHERE id=$1',self.member),Decimal('15.00'))
            capture = {'request_id':request_id,'settlement_id':settlement_id,'amount':'2.50'}
            report = {'report_id':report_id,**capture}
            response = await client.post('/api/merchant/terminal-report',json=report,headers=headers)
            self.assertEqual((await response.json())['status'],'awaiting_capture')
            for _ in range(2):
                response = await client.post('/api/merchant/capture',json=capture,headers=headers)
                self.assertEqual((await response.json())['status'],'posted')
            response = await client.post('/api/merchant/terminal-report',json=report,headers=headers)
            self.assertEqual((await response.json())['status'],'reconciled')
        self.assertEqual(await self.pool.fetchval("SELECT COUNT(*) FROM transactions WHERE type='purchase'"),1)
        self.assertEqual(await self.pool.fetchval('SELECT COUNT(*) FROM transactions'),2)
        self.assertEqual(await self.pool.fetchval('SELECT balance FROM accounts WHERE id=$1',self.member),Decimal('17.50'))

    @unittest.skipUnless(os.getenv('SHADYBANK_TEST_BROWSER') == '1', 'Playwright Chromium opt-in')
    async def test_browser_totp_login_and_posted_receipt(self):
        from playwright.async_api import async_playwright, expect
        await self.post_merchant_transaction()
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                page = await browser.new_page()
                external_requests = []
                async def local_only(route):
                    if route.request.url.startswith(str(self.front_server.make_url('/'))):
                        await route.continue_()
                    else:
                        external_requests.append(route.request.url)
                        await route.abort()
                await page.route('**/*', local_only)
                await page.goto(str(self.front_server.make_url('/app/login')))
                await page.locator('input[name=pan]').fill(' '.join(self.card[i:i+4] for i in range(0,len(self.card),4)))
                code = self.otp.now()
                await page.locator('input[name=otp]').fill(code[:3]+' '+code[3:])
                await page.get_by_role('button',name='Log In').click()
                await expect(page.get_by_role('heading',name='Shadybucks: Account Overview')).to_be_visible()
                await expect(page.get_by_text('Demo Caller',exact=True)).to_be_visible()
                await expect(page.get_by_text('Posted Transactions',exact=True)).to_be_visible()
                await expect(page.get_by_text('Demo POS',exact=False)).to_be_visible()
                await expect(page.get_by_text('17.50',exact=True).first).to_be_visible()
                await expect(page.get_by_text('2.50',exact=True)).to_be_visible()
                await page.locator('img.logo').evaluate('(image) => image.decode()')
                self.assertGreater(await page.locator('img.logo').evaluate('(image) => image.naturalWidth'), 0)
                self.assertEqual(external_requests, [])
                if os.getenv('SHADYBANK_TEST_SCREENSHOT'):
                    await page.screenshot(path=os.environ['SHADYBANK_TEST_SCREENSHOT'],full_page=True)
                await page.get_by_role('button',name='Log out').click()
                await expect(page.get_by_role('button',name='Log In')).to_be_visible()
            finally:
                await browser.close()
