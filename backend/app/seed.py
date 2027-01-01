"""Creates the five banks and the three first logins. Safe to run at every start."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.config import Settings
from app.db import Database, utc_now
from app.portal.passwords import hash_password
from app.portal.tables import Bank, BankStatus, Role, User

BANKS = [
    ("BCB", "Byte City Bank", "BC"),
    ("DOEL", "Doel Wallet", "DW"),
    ("NEON", "Neon Bank", "NB"),
    ("OHB", "Old Harbour Bank", "OH"),
    ("SKY", "Skyline Bank", "SK"),
]


async def seed(db: Database, settings: Settings) -> None:
    """Only adds what is missing, so an admin's later decisions and new passwords survive a restart."""
    logins = [
        (settings.seed_admin_email, settings.seed_admin_password, Role.ADMIN, None),
        (settings.seed_bcb_email, settings.seed_bcb_password, Role.OFFICER, "BCB"),
        (settings.seed_neon_email, settings.seed_neon_password, Role.OFFICER, "NEON"),
    ]
    async with db.transaction() as session:
        rows = [{"id": i, "name": n, "account_prefix": p, "status": BankStatus.NOT_JOINED} for i, n, p in BANKS]
        await session.execute(insert(Bank).values(rows).on_conflict_do_nothing())
        for email, password, role, bank_id in logins:
            if not email or not password or await session.scalar(select(User.id).where(User.email == email.lower())):
                continue
            password_hash = await hash_password(password)
            session.add(
                User(
                    email=email.lower(),
                    password_hash=password_hash,
                    role=role,
                    bank_id=bank_id,
                    approved_at=utc_now(),
                )
            )
            bank = await session.get(Bank, bank_id) if bank_id else None
            if bank and bank.status == BankStatus.NOT_JOINED:
                bank.status, bank.status_changed_at = BankStatus.APPROVED, utc_now()
