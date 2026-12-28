from fastapi import FastAPI,status,HTTPException,status,Depends,Request,Query
from contextlib import asynccontextmanager
import aiohttp
from Shared.finalToken import RoleCheck
from fastapi.concurrency import run_in_threadpool
from sqlmodel import select,null,cast,String
from .models import JobPostPublic,JobPost,Keyword,JobStatus,ClientPublic,Client,ClientHistoryPublic,ClientJobPublic,ExecPublic,ExecReq,Exec
from .db import SessionDep
from Shared.service_urls import APPLICATION_SERVICE_URL, SEEKER_SERVICE_URL
from sqlalchemy.dialects.postgresql import JSONB,array
from typing import List

@asynccontextmanager
async def Lifespan(app:FastAPI): #this is a async function
  app.state.messageSesh=aiohttp.ClientSession()
  yield
  await app.state.messageSesh.close()


app = FastAPI(title='Recruiter Service',summary='provides all info about the recruiters',lifespan=Lifespan)

@app.get('/health-check')
async  def healthCheck():
  return {"service":"recruiter_service","status":"live"}

@app.get('/postings',summary="get all the postings created",description="all postings created will be displayed")
def allJobPost(session:SessionDep,keywords:List[str]|None=Query(default=None)):
  final=[]
  #cast is used to cast or convert the keywords stored as json to string and contains work similar to like key word
  if keywords:
     postings=session.exec(select(JobPost).where(cast(JobPost.keywords,JSONB).has_any(array(keywords)))).fetchall()
     for posting in postings:
          final.append({"id":posting.id,"status":posting.status,"role":posting.role,"rounds":posting.rounds,"description":posting.description,"client":posting.client.client_name if posting.client else None,"keywords":posting.keywords})
     return final
     
     
  postings=session.exec(select(JobPost)).all()
  #add the client name to this endpoint
#   for posting in postings:
#      session.get(Client,posting.)
  for posting in postings:
     final.append({"id":posting.id,"status":posting.status,"role":posting.role,"rounds":posting.rounds,"description":posting.description,"client":posting.client.client_name if posting.client else None ,"keywords":posting.keywords})
     
     
  return final

@app.get('/posting',summary="get one specific posting created",description="posting queried based on id")
def oneJobPost(session:SessionDep,id:int):
  posting=session.get(JobPost,id) #does not raise an error if not found
  if posting is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="posting not available")
  if posting:
     return {"id":posting.id,"status":posting.status,"role":posting.role,"rounds":posting.rounds,"description":posting.description,"client":posting.client.client_name if posting.client else None,"keywords":posting.keywords}

@app.post("/createPosting")
def createPosting(job:JobPostPublic,session:SessionDep,recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  try:
    #never give foreign key as 0 value if default is None 0 as a value not allowed
    opportunity=JobPost(role=job.role,description=job.description,keywords=job.keywords,status=JobStatus.open,client_id=job.client_id,rounds=["Mock Round"]+job.rounds)
    session.add(opportunity)
    session.commit()
    session.refresh(opportunity)
    return opportunity
  except:
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="something went wrong") 


@app.post("/applied")
async def jobMetrics(request:Request,id:int,session:SessionDep,recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  async with app.state.messageSesh.get(f'{APPLICATION_SERVICE_URL}/applications',params={'job_id':id},headers=internal_headers) as resp:
    collection=await resp.json()
    return collection  


# jobs can be in any one of three states or statuses hold,closed,open ,can have a fourth state cancelled if thats the case then create a flag for that to be deleted from the main db to a secondry db but this fourth state is out of scope for now.  

#build some kind of search so that a recruiter can see candidates based on fields 

#build the cancelled workflow of the job and also the client soft offloading

@app.get('/searchCandidate')
async def searchCandidate(search:List[str]|None=Query(default=None),recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  async with app.state.messageSesh.get(f'{SEEKER_SERVICE_URL}/seekers',params={"search":search}) as resp:
    candidates = await resp.json()
    return candidates


@app.post('/recruit')
async def recruitCandidate(request:Request,id:int,job:int,recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  async with app.state.messageSesh.post(f'{APPLICATION_SERVICE_URL}/createApplication',json={"job_id":job,"cand_id":id},headers=internal_headers) as resp:
    candidate=await resp.json()
    if resp.status!=201:
       raise HTTPException(status_code=status.HTTP_405_METHOD_NOT_ALLOWED,detail="cannot apply for students who left our platform")
    return candidate

@app.put('/statusOpener')
def statusOpen(id:int,session:SessionDep,recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  job=session.get(JobPost,id)
  if job.status in [JobStatus.hold , JobStatus.closed , None]: #is checks object identity for single object not to be used here
    job.status=JobStatus.open

    session.commit()
    session.refresh(job)
    return job
  else:
    return job  

@app.put('/statusCloser')
def statusClose(id:int,session:SessionDep,recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  job=session.get(JobPost,id)
  if job.status in [JobStatus.hold , JobStatus.open , None]: #is checks object identity for single object not to be used here
    job.status=JobStatus.closed

    session.commit()
    session.refresh(job)
    return job
  else:
    return job  

@app.put('/statusHold')
def statusHold(id:int,session:SessionDep,recruiter:dict=Depends(RoleCheck(['recruiter','staffing']))):
  job=session.get(JobPost,id)
  if job.status in [JobStatus.closed , JobStatus.open , None]: #is checks object identity for single object not to be used here
    job.status=JobStatus.hold

    session.commit()
    session.refresh(job)
    return job
  else:
    return job         

#also create the custom rounds for each job and change them based on performance of the applicant by the recuiter or staffing comp and also a way for applicants to see their progress where they are and for a recuiter to see the entire history !!! main concern

# when working with moving a candidate forward or rejecting its important that recruiters forward applications not the candidate directly so use application id not cand_id -> this is very dangerous 

@app.put('/forward')
async def appForward(request:Request,id:int,update:str|None=None,user:dict=Depends(RoleCheck(['recruiter','staffing']))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  async with app.state.messageSesh.put(f'{APPLICATION_SERVICE_URL}/forward',params={"id":id,"update":update},headers=internal_headers) as resp:
    main=await resp.json()
  return main  



@app.put('/reject')
async def appReject(request:Request,id:int,update:str|None=None,user:dict=Depends(RoleCheck(["recruiter","staffing"]))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  async with app.state.messageSesh.put(f'{APPLICATION_SERVICE_URL}/statusRejecter',params={"app_id":id,"update":update},headers=internal_headers) as resp:
      main=await resp.json()
  return main
  

# a recuiter to see the entire history
@app.get("/progress",summary="endpoint to view progress",description="endpoint to get the progress of a candidate for a jobposting",status_code=200)
async def appProgress(session:SessionDep,app_id:int,user:dict=Depends(RoleCheck(['recruiter','staffing']))):
  async with app.state.messageSesh.get(f'{APPLICATION_SERVICE_URL}/application',params={"id":app_id}) as resp:
    application=await resp.json()
    if resp.status!=200:
      raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail=application.get('detail'))
    
  if application.get("status") == "rejected":
      return "application has been rejected"
  if application.get("status") == "selected":
        return "application has been selected"
  if application.get("status") == "withdraw":
      return "user withdrew his application"
  job_id=application.get('job_id')
  curr=application.get('current_round')
  posting=await run_in_threadpool(session.get,JobPost,job_id) #this must be async compliant , run in threadpool
  rounds=posting.rounds 
  if curr is None and application.get("status")=="submitted":
      return {"available_rounds":rounds,"status":"submitted still not yet reviewed"}
    
  if len(rounds)>curr and application.get('status')=="reviewed":
      return {"available_rounds":rounds,"current_round":rounds[curr]}
  
  if curr >= len(rounds):
          return {"available_rounds":rounds,"status":"all rounds completed, awaiting final decision"}



# ADD client which is company and a company can have multiple roles avaialable company->jobpost parent child relationship. 
@app.get('/clientHistory',status_code=status.HTTP_200_OK,response_model=ClientHistoryPublic,summary="get client history",description="this includes all the jobs posted by this particular company through our ats portal")
def clientHistory(session:SessionDep,id:int,user:dict=Depends(RoleCheck(['staffing','recruiter']))):
   client_history=session.get(Client,id)
   if client_history is None:
      raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="client not found")
   jobs=session.exec(select(JobPost).where(JobPost.client_id==id)).all()
   executives=session.exec(select(Exec).where(Exec.client_id==id)).all()
   return {
      "client_id":client_history.client_id,
      "client_name":client_history.client_name,
      "client_email":client_history.client_email,
      "client_address_1":client_history.client_address_1,
      "client_address_2":client_history.client_address_2,
      "job_postings":jobs,
      "executives":executives,
      "job_count":len(jobs),
      "executive_count":len(executives),
   }


@app.post("/addClient",status_code=status.HTTP_201_CREATED,summary="client onboarding",description="Endpoint to onboard a client entity")
async def addClient(session:SessionDep,patner:ClientPublic,user:dict=Depends(RoleCheck(['staffing','recruiter']))):
   new = Client(client_email=patner.client_email,client_name=patner.client_name,client_address_1=patner.client_address_1,client_address_2=patner.client_address_2)
   session.add(new)
   session.commit()
   session.refresh(new)
   return new
# @app.get("/getClient",status_code=status.HTTP_200_OK)
# def getClient(session:SessionDep,id:int):
#    client=session.get(Client,id)
#    if not client:
#       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="not available")
#    return client 

@app.get("/clients")
async def allClients(session:SessionDep,user:dict=Depends(RoleCheck(['staffing','recruiter']))):
   statement=select(Client)
   new = await run_in_threadpool(session.exec,statement)
   clients=new.all()
   return clients

@app.put('/tagJob',status_code=status.HTTP_201_CREATED,summary="endpoint to tag jobs to client",description="tag a unique jobposting to a client,duplicates not allowed")
def tagJob(session:SessionDep,job_id:int,client_id:int,recuiter:dict=Depends(RoleCheck(["staffing","recruiter"]))):
   try:
    job=session.get(JobPost,job_id)
    client=session.get(Client,client_id)
    if not client:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="client not found")
    if not job:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="job not found")
    job.client_id=client.client_id
    session.commit()
    session.refresh(job)
    return job
   except Exception as e:
      raise HTTPException(status_code=status.HTTP_409_CONFLICT,detail="duplicates not allowed")

# client soft offloading after the demo to -> hold status front end color change

@app.post("/createExec",status_code=status.HTTP_201_CREATED,summary="endpoint to create an executive",description="create an HR executive that can be assigned to a client or job",response_model=ExecPublic)
def createExec(session:SessionDep,chap:ExecReq,user:dict=Depends(RoleCheck(['staffing','recruiter']))):
   try:
    job=session.get(JobPost,chap.job_id) if chap.job_id is not None else None
    if chap.job_id is not None and job is None:
       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="job not found")
    client_id=chap.client_id if chap.client_id is not None else (job.client_id if job else None)
    if client_id is not None and session.get(Client,client_id) is None:
       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="client not found")
    if job is not None and chap.client_id is not None and job.client_id not in (None,chap.client_id):
       raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="job belongs to another client")
    executive=Exec(name=chap.name,email=chap.email,phone=chap.phone,client_id=client_id)
    session.add(executive)
    session.commit()
    session.refresh(executive)
    if job is not None:
       if job.client_id is None and client_id is not None:
          job.client_id=client_id
       job.exec_id=executive.id
       session.add(job)
       session.commit()
       session.refresh(executive)
    return executive
   except HTTPException:
      raise
   except Exception as e:
      raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="try again")

@app.put("/tagExec",status_code=status.HTTP_200_OK,summary="tag an executive to a client",description="associate an executive with a client",response_model=ExecPublic)
def tagExec(session:SessionDep,client_id:int,exec_id:int,user:dict=Depends(RoleCheck(['staffing','recruiter']))):
   try:
    executive=session.get(Exec,exec_id)
    if executive is None:
       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="executive not found")
    client=session.get(Client,client_id)
    if client is None:
       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="client not found")
    executive.client_id=client_id
    session.commit()
    session.refresh(executive)
    return executive
   except HTTPException:
      raise
   except Exception as e:
         raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="try again")

@app.put("/tagExecJob",status_code=status.HTTP_200_OK,summary="tag an executive to a job",description="associate an executive with a job",response_model=ClientJobPublic)
def tagExecJob(session:SessionDep,job_id:int,exec_id:int,user:dict=Depends(RoleCheck(['staffing','recruiter']))):
   try:
    job=session.get(JobPost,job_id)
    if job is None:
       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="job not found")
    executive=session.get(Exec,exec_id)
    if executive is None:
       raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="executive not found")
    if executive.client_id is not None and job.client_id not in (None,executive.client_id):
       raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="executive belongs to another client")
    if job.client_id is None and executive.client_id is not None:
       job.client_id=executive.client_id
    job.exec_id=exec_id
    session.commit()
    session.refresh(job)
    return job
   except HTTPException:
      raise
   except Exception as e:
         raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="try again")   
   
@app.get("/clientApplications",status_code=status.HTTP_200_OK,summary="endpoint to get the total applications of a candidate",description="for internal amd external questioning")
async def clientApplications(request:Request,id:int,user:dict=Depends(RoleCheck(["recruiter","staffing"]))):
   auth_token=request.headers.get("Authorization")
   token={"Authorization":auth_token} if auth_token else {}
   async with app.state.messageSesh.get(f"{APPLICATION_SERVICE_URL}/applications",params={"cand_id":id},headers=token) as resp:
      applications= await resp.json()

      if resp.status!=200:
         raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail=applications.get('detail'))
      return applications,len(applications)
