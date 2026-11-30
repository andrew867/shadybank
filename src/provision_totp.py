"""Explicit console-only TOTP enrollment for an existing bank account."""

import argparse
import asyncio
import os

import asyncpg
import pyotp


async def enroll_totp(pool, account_id):
    async with pool.acquire() as connection:
        async with connection.transaction():
            account = await connection.fetchrow('SELECT id FROM accounts WHERE id=$1 FOR UPDATE', account_id)
            if account is None:
                raise ValueError('Account does not exist')
            if await connection.fetchval("SELECT EXISTS(SELECT 1 FROM secrets WHERE account_id=$1 AND type='totp')", account_id):
                raise ValueError('Account already has a TOTP credential; do not overwrite an enrolled account')
            secret = pyotp.random_base32()
            await connection.execute("INSERT INTO secrets(account_id,type,secret) VALUES($1,'totp',$2)", account_id, secret)
    return pyotp.TOTP(secret).provisioning_uri(name=f'Account {account_id}', issuer_name='Shadybucks')


async def main():
    parser = argparse.ArgumentParser(description='Enroll TOTP for an existing bank account')
    parser.add_argument('--account-id', required=True, type=int)
    args = parser.parse_args()
    if args.account_id <= 0:
        parser.error('Choose an existing positive account ID')
    dsn = os.getenv('SHADYBANK_DATABASE_URL')
    pool = await asyncpg.create_pool(**({'dsn': dsn} if dsn else {'database': 'shadybucks'}))
    try:
        uri = await enroll_totp(pool, args.account_id)
        print('Private enrollment URI. Import into an authenticator and keep it out of messages and logs:')
        print(uri)
    finally:
        await pool.close()


if __name__ == '__main__':
    asyncio.run(main())
