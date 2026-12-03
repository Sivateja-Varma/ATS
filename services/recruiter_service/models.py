from sqlmodel import SQLModel,Field,JSON,Column,Relationship,UniqueConstraint
from typing import List,Optional
from enum import Enum
from pydantic import field_validator

class Keyword(str,Enum):
  python="python"
  java="java"
  javascript="javascript"


class JobStatus(str,Enum):
  open="open" #the job role is open and recruiters can pull in candidates and also seekers can apply.
  hold="hold" #recruiters cannot pull students or candidates can apply and the job role is displayed. 
  closed="closed" #job role is not shown at all.

#rounds should be a list of strings and each should be custom and in every round that the seeker passes the round is popped out of the list which is shown to the user when he is tracking the progress  
# do not pop as the full history context is lost just diplay besed on the index !!!


class JobPostPublic(SQLModel):
  role:str
  description:str = Field(max_length=3000) 
  keywords:List[str]=Field(sa_column=Column(JSON)) #Column objects aren't meant for non-table models.
  rounds:list[str]=Field(sa_column=Column(JSON))
  client_id:int|None=Field(default=None)

# a generic first round for every jobposting
 

class JobPost(JobPostPublic,table=True):
  __table_args__=(
        UniqueConstraint("client_id","role",name="unq_check"),
    )
  id : int | None= Field(default=None,primary_key=True)
  status:str | None = Field(default=None)
  client_id:int | None = Field(default=None,foreign_key="client.client_id")
  client:Optional["Client"] = Relationship(back_populates="job_postings")
  exec_id:int|None = Field(default=None,foreign_key="exec.id")
  exec:Optional["Exec"]=Relationship(back_populates="job_postings")


class ClientPublic(SQLModel):
  client_email: str =Field(unique=True,index=True)
  client_address_1: str|None =Field(default=None,max_length=500)
  client_address_2: str|None =Field(default=None,max_length=500)
  client_name:str = Field(min_length=2,index=True)

class ClientJobPublic(SQLModel):
  id:int
  role:str
  description:str
  keywords:List[str]
  rounds:list[str]
  status:str|None=None
  client_id:int|None=None
  exec_id:int|None=None

class ExecPublic(SQLModel):
  id:int
  name:str
  email:str
  phone:str
  client_id:int|None=None

class ClientHistoryPublic(SQLModel):
  client_id:int
  client_name:str
  client_email:str
  client_address_1:str|None=None
  client_address_2:str|None=None
  job_postings:List[ClientJobPublic]=[]
  executives:List[ExecPublic]=[]
  job_count:int=0
  executive_count:int=0

class Exec(SQLModel,table=True):
   # SQLAlchemy requires __table_args__ to be a tuple or dict. Change (UniqueConstraint(...)) to (UniqueConstraint(...),) (just like you did in JobPost).
  id: int | None = Field(default=None,primary_key=True)
  name:str
  email:str = Field(unique=True)
  phone:str = Field(unique=True,max_length=20)
  client_id:int|None = Field(default=None,foreign_key="client.client_id")
  client:Optional["Client"] = Relationship(back_populates="executives")  
  job_postings:List[JobPost] = Relationship(back_populates="exec")

class Client(SQLModel,table=True):
  client_id:int|None = Field(default=None,primary_key=True)
  client_email: str =Field(unique=True,index=True)
  client_address_1: str|None =Field(default=None,max_length=500)
  client_address_2: str|None =Field(default=None,max_length=500)
  client_name:str = Field(min_length=2,index=True)
  job_postings:List[JobPost] = Relationship(back_populates="client")
  executives:List[Exec]= Relationship(back_populates="client")



class ExecReq(SQLModel):
  name:str
  email:str
  phone:str
  job_id:int|None=None
  client_id:int|None=None
