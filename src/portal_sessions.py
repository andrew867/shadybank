"""Account-scoped portal session invalidation, independent of merchant/member tokens."""

SESSION_TTL = 2592000


def account_lock(redis, account_id):
    return redis.lock(f'portal_account_lock:{account_id}', timeout=30, blocking_timeout=10)


async def put_session(redis, token, account_id):
    epoch = await redis.get(f'portal_account_epoch:{account_id}') or '0'
    async with redis.pipeline(transaction=True) as pipe:
        pipe.setex(f'auth_token:{token}', SESSION_TTL, account_id)
        pipe.setex(f'auth_token_epoch:{token}', SESSION_TTL, epoch)
        await pipe.execute()


async def session_account(redis, token):
    account = await redis.get(f'auth_token:{token}')
    if account is None:
        return None
    current = await redis.get(f'portal_account_epoch:{account}') or '0'
    issued = await redis.get(f'auth_token_epoch:{token}') or '0'
    if current != issued:
        return None
    return int(account)


async def delete_session(redis, token):
    await redis.delete(f'auth_token:{token}', f'auth_token_epoch:{token}')
