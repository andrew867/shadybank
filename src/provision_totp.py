"""Explicit console-only TOTP enrollment for an existing bank account."""

import argparse
import asyncio
import os

import asyncpg
import pyotp
from virtual_card_identifier import bank_card_identifier


async def _enroll_locked(connection, account_id):
    if await connection.fetchval("SELECT EXISTS(SELECT 1 FROM secrets WHERE account_id=$1 AND type='totp')", account_id):
        raise ValueError('Account already has a TOTP credential; do not overwrite an enrolled account')
    secret = pyotp.random_base32()
    await connection.execute("INSERT INTO secrets(account_id,type,secret) VALUES($1,'totp',$2)", account_id, secret)
    return pyotp.TOTP(secret).provisioning_uri(name=f'Account {account_id}', issuer_name='Shadybucks')


async def enroll_totp(pool, account_id):
    async with pool.acquire() as connection:
        async with connection.transaction():
            account = await connection.fetchrow('SELECT id FROM accounts WHERE id=$1 FOR UPDATE', account_id)
            if account is None:
                raise ValueError('Account does not exist')
            return await _enroll_locked(connection, account_id)


async def create_virtual_account_locked(connection, name):
    """Provision a virtual account within the caller's database transaction."""
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise ValueError('Choose an account name of 1 to 80 characters')
    name = name.strip()
    account_id = await connection.fetchval('INSERT INTO accounts(name) VALUES($1) RETURNING id', name)
    identifier = bank_card_identifier(account_id)
    await connection.execute(
        "INSERT INTO cards(pan,account_id,name,expires,status,product_type) VALUES($1,$2,$3,'3801','activated','virtual')",
        identifier, account_id, name)
    uri = await _enroll_locked(connection, account_id)
    return account_id, identifier, uri


async def create_virtual_account(pool, name):
    """Provision a new zero-balance bank-only virtual account and TOTP atomically."""
    async with pool.acquire() as connection:
        async with connection.transaction():
            return await create_virtual_account_locked(connection, name)


async def main():
    parser = argparse.ArgumentParser(description='Enroll TOTP or create a zero-balance virtual bank account')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--account-id', type=int)
    mode.add_argument('--new-virtual-account', metavar='NAME')
    args = parser.parse_args()
    if args.account_id is not None and args.account_id <= 0:
        parser.error('Choose an existing positive account ID')
    dsn = os.getenv('SHADYBANK_DATABASE_URL')
    pool = await asyncpg.create_pool(**({'dsn': dsn} if dsn else {'database': 'shadybucks'}))
    try:
        if args.new_virtual_account is not None:
            account_id, identifier, uri = await create_virtual_account(pool, args.new_virtual_account)
            print(f'New virtual account: {account_id} (zero opening balance)')
            print(f'Private portal identifier: {identifier}')
        else:
            uri = await enroll_totp(pool, args.account_id)
        print('Private enrollment URI. Import into an authenticator and keep it out of messages and logs:')
        print(uri)
    finally:
        await pool.close()


if __name__ == '__main__':
    asyncio.run(main())
