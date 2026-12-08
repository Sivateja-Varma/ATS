from sqlmodel import SQLModel,Field,column
from typing import List
from enum import Enum
from pydantic import AfterValidator,EmailStr
from typing_extensions import Annotated

ALLOWED_DOMAINS=["hotmail.com","yahoo.com","gmail.com","email.com"]

def allowedCheck(email:str)->str:
  domain = email.split("@")[1]
  if domain not in ALLOWED_DOMAINS:
    raise ValueError("only hotmail.com, yahoo.com, gmail.com and email.com")
  return email

RestrictedEmail=Annotated[EmailStr,AfterValidator(allowedCheck)]


class Roles(str,Enum):
  recruiter="recruiter"
  seeker="seeker"
  staffing="staffing"

class UserReq(SQLModel):
  email:str
  name:str
  user_pass:str
  role:str

class FixedReq(SQLModel):
  email:RestrictedEmail = Field(index=True,unique=True)
  name:str
  user_pass:str
    
class UserUpdate(SQLModel):
  name:str|None = Field(default=None,min_length=1)
  email:RestrictedEmail|None = Field(default=None,min_length=1)  

class LoginModel(SQLModel):
  email:RestrictedEmail = Field(index=True,unique=True)
  password:str  

class UserPublic(SQLModel):
  id:int
  email:str  
  name:str
  role:str

class RegUSer(UserReq):
  role:Roles  

class User(UserReq,table=True):
  id : int|None = Field(default=None,primary_key=True)  
  email:RestrictedEmail = Field(index=True,unique=True)
