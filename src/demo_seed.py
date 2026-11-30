"""Idempotent, explicitly isolated virtual account seed and demo login recovery."""

import argparse
import asyncio
import json
import os
import stat
import tempfile
from pathlib import Path
from uuid import UUID

import asyncpg
import pyotp
import redis.asyncio as redis

from portal_sessions import account_lock
from provision_totp import create_virtual_account_locked


async def read_demo(db):
    marker = await db.fetchrow("SELECT * FROM demo_bank_seed WHERE seed_name='demo-v1'")
    if marker is None:
        raise ValueError('No declared Demo account exists')
    rows = await db.fetch(
        "SELECT c.pan,s.secret,a.balance,a.available,c.product_type FROM accounts a "
        "JOIN cards c ON c.account_id=a.id JOIN secrets s ON s.account_id=a.id "
        "WHERE a.id=$1 AND c.product_type='virtual' AND s.type='totp'",
        marker['account_id'])
    if len(rows) != 1:
        raise ValueError('Demo account requires manual review; no credential was replaced')
    row = rows[0]
    receipt = {
        'portal_identifier': row['pan'],
        'totp_enrollment_uri': pyotp.TOTP(row['secret']).provisioning_uri(
            name=f"Account {marker['account_id']}", issuer_name='Shadybucks'),
    }
    report = {
        'seed_version': 1, 'profile': 'isolated-demo', 'account_id': marker['account_id'],
        'merchant_account_id': marker['merchant_account_id'],
        'opening_credit_transaction_id': marker['funding_transaction_id'],
        'product_type': row['product_type'], 'balance': str(row['balance']),
        'available': str(row['available']),
    }
    return receipt, report


async def seed_demo(pool):
    async with pool.acquire() as db:
        async with db.transaction():
            await db.execute("SELECT pg_advisory_xact_lock(hashtext('shadybank-demo-v1'))")
            created = not await db.fetchval("SELECT EXISTS(SELECT 1 FROM demo_bank_seed WHERE seed_name='demo-v1')")
            if created:
                if await db.fetchval('SELECT EXISTS(SELECT 1 FROM accounts)'):
                    raise ValueError('Initial Demo seed requires an empty account database')
                funding = await db.fetchval(
                    "INSERT INTO accounts(name,balance,available,special) VALUES('Demo opening funds',100,100,true) RETURNING id")
                account, _, _ = await create_virtual_account_locked(db, 'Demo Caller')
                merchant = await db.fetchval(
                    "INSERT INTO accounts(name,partner) VALUES('Demo POS',true) RETURNING id")
                await db.execute('UPDATE accounts SET balance=balance-20,available=available-20 WHERE id=$1', funding)
                await db.execute('UPDATE accounts SET balance=balance+20,available=available+20 WHERE id=$1', account)
                credit = await db.fetchval(
                    "INSERT INTO transactions(debit_account,credit_account,amount,type,description) "
                    "VALUES($1,$2,20,'credit_points','Demo opening balance') RETURNING id", funding, account)
                await db.execute(
                    "INSERT INTO demo_bank_seed(seed_name,account_id,merchant_account_id,funding_account_id,funding_transaction_id) "
                    "VALUES('demo-v1',$1,$2,$3,$4)", account, merchant, funding, credit)
            receipt, report = await read_demo(db)
            report['created'] = created
            return receipt, report


async def rotate_demo_login(pool, cache, rotation_id):
    if not isinstance(rotation_id, UUID) or rotation_id.int == 0:
        raise ValueError('Choose a nonzero stable rotation UUID')
    account = await pool.fetchval("SELECT account_id FROM demo_bank_seed WHERE seed_name='demo-v1'")
    if account is None:
        raise ValueError('Seed the isolated Demo before rotating its login')
    async with account_lock(cache, account):
        async with pool.acquire() as db:
            async with db.transaction():
                marker = await db.fetchrow("SELECT * FROM demo_bank_seed WHERE seed_name='demo-v1' FOR UPDATE")
                if marker['account_id'] != account:
                    raise ValueError('Demo account marker changed')
                seen = await db.fetchval('SELECT EXISTS(SELECT 1 FROM demo_login_rotations WHERE rotation_id=$1)', rotation_id)
                if seen and marker['last_rotation_id'] != rotation_id:
                    raise ValueError('This rotation was superseded; use a new explicit request ID')
                if not seen:
                    await read_demo(db)
                    await db.execute(
                        "UPDATE secrets SET secret=$1,last_used=NULL WHERE account_id=$2 AND type='totp'",
                        pyotp.random_base32(), account)
                    await db.execute('INSERT INTO demo_login_rotations(rotation_id,account_id) VALUES($1,$2)', rotation_id, account)
                    await db.execute("UPDATE demo_bank_seed SET last_rotation_id=$1 WHERE seed_name='demo-v1'", rotation_id)
                    # Before the database commits, revoke every old portal session for this account.
                    await cache.incr(f'portal_account_epoch:{account}')
                receipt, report = await read_demo(db)
                report['created'] = False
                report['login_rotated'] = not seen
                return receipt, report


def write_receipts(directory, receipt, report, allow_replace=False):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or (os.name == 'posix' and stat.S_IMODE(directory.stat().st_mode) & 0o077):
        raise ValueError('Receipt directory must be private (0700 on POSIX)')
    private = directory / 'private-login.json'
    if private.is_symlink():
        raise ValueError('Receipt path must not be a symbolic link')
    if private.exists():
        if os.name == 'posix' and stat.S_IMODE(private.stat().st_mode) & 0o077:
            raise ValueError('Existing private receipt must have 0600 permissions')
        if not allow_replace and json.loads(private.read_text()) != receipt:
            raise ValueError('Existing private receipt does not match the declared Demo; review or explicitly rotate')
    for path, data in ((private, receipt), (directory / 'seed-report.json', report)):
        if path == private and path.exists() and not allow_replace:
            continue
        fd, temporary = tempfile.mkstemp(prefix='.seed-', dir=directory)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as output:
                json.dump(data, output, indent=2)
                output.write('\n')
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


async def main():
    parser = argparse.ArgumentParser(description='Seed or recover the declared isolated virtual bank Demo')
    parser.add_argument('--receipt-dir', required=True)
    parser.add_argument('--rotate-login', type=UUID, metavar='REQUEST_UUID')
    args = parser.parse_args()
    if os.getenv('SHADYBANK_DEMO_SEED') != '1':
        parser.error('Explicit isolated Demo profile required')
    dsn = os.getenv('SHADYBANK_DATABASE_URL')
    pool = await asyncpg.create_pool(**({'dsn': dsn} if dsn else {'database':'shadybucks'}))
    try:
        if args.rotate_login:
            cache = redis.from_url(os.getenv('SHADYBANK_REDIS_URL','redis://redis'), decode_responses=True)
            try:
                receipt, report = await rotate_demo_login(pool, cache, args.rotate_login)
            finally:
                await cache.aclose()
        else:
            receipt, report = await seed_demo(pool)
        write_receipts(args.receipt_dir, receipt, report, allow_replace=bool(args.rotate_login))
        print(json.dumps(report, sort_keys=True))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    finally:
        await pool.close()


if __name__ == '__main__':
    asyncio.run(main())
