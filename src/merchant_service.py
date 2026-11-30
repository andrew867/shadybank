"""Independent, opt-in HTTP service for scoped merchant instruments."""

import os
import asyncio
import logging
import redis.asyncio as redis
import asyncpg
from aiohttp import web
from merchant_api import MerchantAPI
from merchant_recovery import expire_scoped_holds


class MerchantService:
    def __init__(self):
        self._app = web.Application(client_max_size=1024)
        self._psql_pool = None
        self._redis_pool = None
        self._recovery_task = None
        self._recovery_healthy = True
        self._app.on_startup.append(self.start)
        self._app.on_cleanup.append(self.stop)
        self._app.add_routes([web.get('/health', self.health)])
        self.merchant = MerchantAPI(self)

    async def start(self, app):
        if self.merchant.recovery_enabled:
            if len(self.merchant.key) < 32 or self.merchant.merchant is None:
                raise RuntimeError('Hold recovery requires the scoped merchant configuration')
            interval = os.getenv('SHADYBANK_MERCHANT_HOLD_EXPIRY_INTERVAL_SECONDS', '30')
            if not interval.isdecimal() or not 1 <= int(interval) <= 3600:
                raise RuntimeError('Hold expiry interval must be between 1 and 3600 seconds')
            self._recovery_interval = int(interval)
        try:
            dsn = os.getenv('SHADYBANK_DATABASE_URL')
            options = {'dsn': dsn} if dsn else {'database': 'shadybucks'}
            self._psql_pool = await asyncpg.create_pool(**options, min_size=1, max_size=10)
            self._redis_pool = redis.from_url(os.getenv('SHADYBANK_REDIS_URL', 'redis://redis'), decode_responses=True)
            await self._redis_pool.ping()
            if self.merchant.recovery_enabled:
                if not await self._psql_pool.fetchval(
                        'SELECT EXISTS(SELECT 1 FROM accounts WHERE id=$1 AND partner AND NOT admin AND NOT special)',
                        self.merchant.merchant):
                    raise RuntimeError('Hold recovery requires a merchant account')
                if not await self._psql_pool.fetchval(
                        "SELECT to_regclass('merchant_release_requests') IS NOT NULL "
                        "AND to_regclass('merchant_hold_recovery_events') IS NOT NULL"):
                    raise RuntimeError('Apply the hold recovery migration before enabling recovery')
                self._recovery_task = asyncio.create_task(self.expire_holds())
        except BaseException:
            await self.stop(app)
            raise

    async def expire_holds(self):
        while True:
            try:
                await expire_scoped_holds(self._psql_pool, self.merchant.merchant)
                self._recovery_healthy = True
            except asyncio.CancelledError:
                raise
            except Exception:
                self._recovery_healthy = False
                logging.error('Scoped hold expiry failed; merchant health is unavailable')
            await asyncio.sleep(self._recovery_interval)

    async def stop(self, app):
        if self._recovery_task is not None:
            self._recovery_task.cancel()
            try:
                await self._recovery_task
            except asyncio.CancelledError:
                pass
        if self._redis_pool is not None:
            await self._redis_pool.aclose()
        if self._psql_pool is not None:
            await self._psql_pool.close()

    async def health(self, request):
        try:
            await self._psql_pool.fetchval('SELECT 1')
            await self._redis_pool.ping()
            if not self._recovery_healthy:
                raise RuntimeError('Hold expiry is unavailable')
            if self.merchant.capture_enabled and not await self._psql_pool.fetchval(
                    "SELECT to_regclass('merchant_capture_requests') IS NOT NULL AND EXISTS("
                    "SELECT 1 FROM pg_index WHERE indexrelid=to_regclass('transactions_purchase_authorization_once') "
                    "AND indisvalid AND indisunique)"):
                raise RuntimeError('Capture schema is unavailable')
        except Exception:
            raise web.HTTPServiceUnavailable(text='Merchant service unavailable') from None
        return web.json_response({'status': 'healthy'})


if __name__ == '__main__':
    web.run_app(MerchantService()._app, host='0.0.0.0', port=8080, access_log=None)
