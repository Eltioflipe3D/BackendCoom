import os
from datetime import datetime
import bcrypt
from dotenv import load_dotenv, find_dotenv

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
import uvicorn
from fastapi import FastAPI, UploadFile, Form, Depends, HTTPException, Header
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, EmailStr

import jwt


# Load environment variables first
#.env.local is where the real keys live (git ignores it), .env is just the empty template
load_dotenv(find_dotenv(".env.local"))
load_dotenv()

#CONSTANTS
JWT_SECRET = os.getenv("JWT_SECRET")


class User(BaseModel):
    username: str = Field(min_length=3, max_length=20)
    email: EmailStr
    password: str = Field(min_length=12, max_length=64)

#just username + pass for login
class loginUser(BaseModel):
    username: str
    password: str


#connect stuff

#aiven only allows 20 connections, so max 10 to leave some free
pool = ConnectionPool(
    os.getenv("DATABASE_URL"),
    min_size=1,
    max_size=10,
    kwargs={"row_factory": dict_row},
    check=ConnectionPool.check_connection,
    open=True,
)

#each user is a JSON document, so /me/updatefield can still add any field it wants
with pool.connection() as conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
            data JSONB NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS rankings (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            username TEXT NOT NULL,
            "bestTime" BIGINT NOT NULL,
            difficulty TEXT NOT NULL
        )
    """)


#these give back the user as a dict (or None)
def findUserById(userId: str):
    with pool.connection() as conn:
        row = conn.execute("SELECT id, data FROM users WHERE id = %s", (userId,)).fetchone()
    return {**row["data"], "_id": row["id"]} if row else None

def findUserByName(username: str):
    with pool.connection() as conn:
        row = conn.execute("SELECT id, data FROM users WHERE data->>'username' = %s", (username,)).fetchone()
    return {**row["data"], "_id": row["id"]} if row else None

#sets one field, creates it if it doesnt exist ("a.b" goes inside a, like mongo did)
def setUserField(userId: str, fieldName: str, fieldValue: str):
    path = fieldName.split(".")
    with pool.connection() as conn:
        for i in range(1, len(path)):
            conn.execute(
                "UPDATE users SET data = jsonb_set(data, %s::text[], '{}') WHERE id = %s AND data #> %s::text[] IS NULL",
                (path[:i], userId, path[:i]),
            )
        conn.execute(
            "UPDATE users SET data = jsonb_set(data, %s::text[], %s) WHERE id = %s",
            (path, Jsonb(fieldValue), userId),
        )

#makes the beatiful beatiful app
coom = FastAPI()
bearer = HTTPBearer()

#hash passwords stuff
#hashed password all fancy
def hashPassword(password: str) -> bytes:
    passwordBytes = password.encode("utf-8")

    #echale sal brooo q este eso ahi aletoriecito
    sal = bcrypt.gensalt()

    return bcrypt.hashpw(passwordBytes,sal)

#true or false
def verifyPassword(password: str, hashed: bytes) -> bool:
    passwordBytes = password.encode("utf-8")
    return bcrypt.checkpw(passwordBytes, hashed)


#DEPENDS -> asks for token and then gives the sweet sweet whole user
def getCurrentUser(creds: HTTPAuthorizationCredentials = Depends(bearer)):
    try:
        decoded = jwt.decode(creds.credentials, JWT_SECRET, algorithms=["HS256"])
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="invalid or expired token")

    user = findUserById(decoded["_id"])
    if not user:
        raise HTTPException(status_code=401, detail="user not found")
    return user




#Register an user
@coom.post("/register")
def register(user: User):

    userExists = findUserByName(user.username)

    if userExists:
        return {"message": "user already exists"}
    else:
        newUser = {
            "username": user.username,
            "email": user.email,
            "password": hashPassword(user.password).decode(),

            #Various stats and stuff, add here for greatness

            "winCount": 0,
            "monsterKills": 0,
            "bossKills": 0,
            "collectablesFound": [],
            "bestTime": 0,
            "deaths": 0,
            "dateJoined": datetime.now().isoformat(),

            #current save file
            "saveLevel": "",
            "saveCurrentHealth": 0,
            "saveMaxHealth": 0,
            "saveWeapons": [],
            "saveUpgrades": [],


        }
        with pool.connection() as conn:
            conn.execute("INSERT INTO users (data) VALUES (%s)", (Jsonb(newUser),))
        return {"message": "user created"}


#Login an user - returns JWT token
@coom.post("/login")
def login(user: loginUser):
    token = None
    dbUser = findUserByName(user.username)

    if dbUser:
        if verifyPassword(user.password, dbUser["password"].encode()):
            # Create JWT token
            token = jwt.encode({
                "_id": str(dbUser["_id"])
            }, JWT_SECRET, algorithm="HS256")

    return {"token": token}


#get current user info
#Requires token
@coom.get("/me")
def me(dbUser: dict = Depends(getCurrentUser)):
    return {
        "username": dbUser["username"],
        "email": dbUser["email"],
        "profilePic": dbUser.get("profilePic"),
        "winCount": dbUser.get("winCount"),
        "monsterKills": dbUser.get("monsterKills"),
        "bossKills": dbUser.get("bossKills"),
        "collectablesFound": dbUser.get("collectablesFound"),
        "bestTime": dbUser.get("bestTime"),
        "deaths": dbUser.get("deaths"),
        "dateJoined": dbUser.get("dateJoined"),
        "saveLevel": dbUser.get("saveLevel"),
        "saveCurrentHealth": dbUser.get("saveCurrentHealth"),
        "saveMaxHealth": dbUser.get("saveMaxHealth"),
        "saveWeapons": dbUser.get("saveWeapons"),
        "saveUpgrades": dbUser.get("saveUpgrades"),
    }




#Change (or set) a user's profile pic
#Requires token
@coom.post("/pfp")
async def changePfp(
    file: UploadFile,
    dbUser: dict = Depends(getCurrentUser)
):
    image = await file.read()

    # Create the profilepics directory if it doesn't exist
    os.makedirs("profilepics", exist_ok=True)

    # Get file extension from uploaded file
    filename = os.path.join("profilepics", f"{dbUser['username']}_pfp.png")

    # Remove existing file if it exists
    if os.path.exists(filename):
        os.remove(filename)

    with open(filename, "wb") as f:
        f.write(image)

    setUserField(dbUser["_id"], "profilePic", filename)
    return {"message": "profile picture updated"}

    



#get an user pfp
@coom.get("/pfp/{username}")
async def getPfp(username: str):
    dbUser = findUserByName(username)

    if dbUser and dbUser.get("profilePic") and os.path.exists(dbUser["profilePic"]):
        return FileResponse(dbUser["profilePic"])
    else:
        return {"message": "user not found or has no pfp"}


#patch a single field, great for updating values and adding new ones, amazing shi ngl
#Requires token
@coom.patch("/me/updatefield")
def updateUserInfo(fieldName: str, fieldValue: str, dbUser: dict = Depends(getCurrentUser)):
    setUserField(dbUser["_id"], fieldName, fieldValue)
    return {"message": True}



#deprecated, cuz no checking if field exists is easier and more fun
#patch a single field, great for updating values
#Requires token
#@coom.patch("/me/updatefield")
#def updateUserInfo(fieldName: str, fieldValue: str, dbUser: dict = Depends(getCurrentUser)):
#    if fieldName in dbUser:
#        setUserField(dbUser["_id"], fieldName, fieldValue)
#        return {"message": True}
#    else:
#        return {"message": False}



#get rankings
#time in seconds
@coom.get("/rankings/{num_rankings}")
def getRankings(num_rankings: int):
    with pool.connection() as conn:
        #0 means no limit, same as mongo
        rankings = conn.execute(
            'SELECT username, "bestTime", difficulty FROM rankings ORDER BY "bestTime", id LIMIT NULLIF(abs(%s::bigint), 0)',
            (num_rankings,),
        ).fetchall()
    rankings_list = []
    for ranking in rankings:
        ranking_dict = {
            "username": ranking["username"],
            "bestTime": ranking["bestTime"],
            "difficulty": ranking["difficulty"],
        }
        rankings_list.append(ranking_dict)
    return rankings_list


#post new ranking
#time in seconds
#Requires token
@coom.post("/rankings")
def postRanking(time: int, difficulty: str, dbUser: dict = Depends(getCurrentUser)):
    with pool.connection() as conn:
        conn.execute(
            'INSERT INTO rankings (username, "bestTime", difficulty) VALUES (%s, %s, %s)',
            (dbUser["username"], time, difficulty),
        )
    return {"message": True}





#this runs the whole program
def main():
    uvicorn.run(coom, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
    


