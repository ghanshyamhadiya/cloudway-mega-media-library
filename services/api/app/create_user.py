"""Provision a local account from an interactive operator terminal."""

import asyncio
from getpass import getpass

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.db.session import AsyncSessionFactory
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services.auth import hash_password


async def create_user(payload: RegisterRequest) -> None:
    async with AsyncSessionFactory() as db:
        db.add(
            User(
                email=payload.email,
                display_name=payload.display_name,
                password_hash=hash_password(payload.password),
            )
        )
        await db.commit()


def main() -> None:
    email = input("Email: ")
    display_name = input("Display name: ")
    password = getpass("Password (12–128 characters): ")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords differ.")
    try:
        payload = RegisterRequest(email=email, display_name=display_name, password=password)
    except ValidationError:
        raise SystemExit("Enter a valid email, display name and password.") from None
    try:
        asyncio.run(create_user(payload))
    except IntegrityError:
        raise SystemExit("Could not create account. The email may already be registered.") from None
    print("Account created. Sign in with the new credentials.")


if __name__ == "__main__":
    main()
