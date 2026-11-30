"""Atomic release and expiry of existing scoped merchant reservations."""

from aiohttp import web


async def lock_scoped_reservation(db, merchant, code):
    return await db.fetchrow(
        'SELECT id,debit_account,credit_account,authorized_debit_amount,status,expires<=NOW() AS overdue '
        'FROM authorizations WHERE credit_account=$1 AND auth_code=$2 FOR UPDATE', merchant, code)


async def release_locked_reservation(db, authorization, amount, source):
    """Caller owns the request and authorization locks in a database transaction."""
    if not authorization or authorization['authorized_debit_amount'] != amount:
        raise web.HTTPConflict(text='Reservation cannot be released')
    if authorization['status'] in ('voided', 'expired'):
        return authorization['status']
    if authorization['status'] != 'pending':
        raise web.HTTPConflict(text='Reservation is no longer pending')
    debit = authorization['debit_account']
    if debit is None or debit == authorization['credit_account']:
        raise web.HTTPConflict(text='Reservation cannot be released')
    if not await db.fetchval('SELECT id FROM accounts WHERE id=$1 FOR UPDATE', debit):
        raise web.HTTPConflict(text='Reservation cannot be released')
    status = 'expired' if authorization['overdue'] else 'voided'
    changed = await db.fetchval(
        "UPDATE authorizations SET status=$2::auth_status WHERE id=$1 AND status='pending' RETURNING id",
        authorization['id'], status)
    if changed is None:
        raise web.HTTPConflict(text='Reservation is no longer pending')
    await db.execute('UPDATE accounts SET available=available+$1,last_updated=NOW() WHERE id=$2', amount, debit)
    await db.execute(
        'INSERT INTO merchant_hold_recovery_events(authorization_id,outcome,amount,source) VALUES($1,$2,$3,$4)',
        authorization['id'], status, amount, source)
    return status


async def expire_scoped_holds(pool, merchant, limit=100):
    """One reservation per transaction; competing workers skip locked requests."""
    count = 0
    for _ in range(limit):
        async with pool.acquire() as db:
            async with db.transaction():
                original = await db.fetchrow(
                    "SELECT r.amount,r.auth_code FROM merchant_authorization_requests r "
                    "JOIN authorizations a ON a.credit_account=r.merchant_account AND a.auth_code=r.auth_code "
                    "WHERE r.merchant_account=$1 AND r.outcome='approved' AND a.status='pending' "
                    "AND a.expires<=NOW() ORDER BY a.expires,a.id FOR UPDATE OF r SKIP LOCKED LIMIT 1", merchant)
                if original is None:
                    break
                authorization = await lock_scoped_reservation(db, merchant, original['auth_code'])
                # A legacy writer may have completed the reservation while this worker waited.
                if authorization and authorization['status'] == 'pending' and authorization['overdue']:
                    await release_locked_reservation(db, authorization, original['amount'], 'expiry')
                    count += 1
    return count
