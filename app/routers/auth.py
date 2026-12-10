from fastapi import APIRouter, Depends, HTTPException
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.db import get_db
from app.deps import current_user
from app.models import User
from app.schemas import AuthOut, LoginIn, RegisterIn, UserOut
from app.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=AuthOut, status_code=201)
def register(body: RegisterIn, db: Database = Depends(get_db)):
    user = User(email=body.email.lower(), password_hash=hash_password(body.password), name=body.name)
    try:
        db.users.insert_one(user.to_doc())
    except DuplicateKeyError:
        raise HTTPException(409, "An account with this email already exists")
    return AuthOut(access_token=create_access_token(user.id), user=UserOut.model_validate(user))


@router.post("/login", response_model=AuthOut)
def login(body: LoginIn, db: Database = Depends(get_db)):
    user = User.from_doc(db.users.find_one({"email": body.email.lower()}))
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong email or password")
    return AuthOut(access_token=create_access_token(user.id), user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user
