from fastapi import FastAPI,status,HTTPException,Form,UploadFile,File,Depends,BackgroundTasks,Request,Query
from fastapi.concurrency import run_in_threadpool
from contextlib import asynccontextmanager
from Shared.finalToken import RoleCheck
from botocore.config import Config
from botocore.exceptions import ClientError
import boto3
import aiohttp
import aiofiles
import logging
import tempfile
from uuid import uuid4
from pydantic import BaseModel,Field as PydanticField
from typing import Annotated,List
from langchain_community.document_loaders import PyPDFLoader
from langchain_core.runnables import RunnablePassthrough,RunnableLambda
from langchain_classic.chains.combine_documents import create_stuff_documents_chain
from langchain_core.prompts import ChatPromptTemplate,MessagesPlaceholder
from langchain_classic.chains.retrieval import create_retrieval_chain
from langchain_core.output_parsers import ListOutputParser
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS
from langchain_groq import ChatGroq
from langchain_ollama import OllamaEmbeddings,ChatOllama
from .models import Seeker,SeekerPublic,SeekerCreation,SeekerUpdate
from langchain_huggingface import HuggingFaceEmbeddings
from .db import SessionDep,Session,engine
from Shared.service_urls import AUTH_SERVICE_URL, APPLICATION_SERVICE_URL, RECRUITER_SERVICE_URL, SEEKER_SERVICE_URL
from sqlmodel import select,String,cast
from sqlalchemy.dialects.postgresql import JSONB,array
import os
from dotenv import load_dotenv
load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)),".env"),override=False)
RESUME_BUCKET = os.getenv("RESUME_BUCKET")
logger = logging.getLogger(__name__)

def resume_storage_client():
  endpoint=os.getenv("AWS_ENDPOINT_URL_S3")
  region=os.getenv("AWS_REGION")
  access_key=os.getenv("AWS_ACCESS_KEY_ID")
  secret_key=os.getenv("AWS_SECRET_ACCESS_KEY")
  missing=[name for name,value in (("RESUME_BUCKET",RESUME_BUCKET),("AWS_ENDPOINT_URL_S3",endpoint),("AWS_REGION",region),("AWS_ACCESS_KEY_ID",access_key),("AWS_SECRET_ACCESS_KEY",secret_key)) if not value]
  if missing:
    raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,detail=f"Resume object storage is missing configuration: {', '.join(missing)}")
  return boto3.client(
    "s3",
    endpoint_url=endpoint,
    region_name=region,
    aws_access_key_id=access_key,
    aws_secret_access_key=secret_key,
    config=Config(signature_version="s3v4",s3={"addressing_style":"path"}),
  )

def upload_resume_object(user_id:int,content:bytes):
  object_key=f"resumes/{user_id}/{uuid4()}.pdf"
  resume_storage_client().put_object(
    Bucket=RESUME_BUCKET,
    Key=object_key,
    Body=content,
    ContentType="application/pdf",
    ContentDisposition="inline; filename=resume.pdf",
  )
  return object_key

def delete_resume_object(object_key:str):
  if object_key and object_key.startswith("resumes/"):
    resume_storage_client().delete_object(Bucket=RESUME_BUCKET,Key=object_key)

def download_resume_to_tempfile(object_key:str):
  temporary_file=tempfile.NamedTemporaryFile(suffix=".pdf",delete=False)
  temporary_file.close()
  try:
    resume_storage_client().download_file(RESUME_BUCKET,object_key,temporary_file.name)
    return temporary_file.name
  except Exception:
    os.unlink(temporary_file.name)
    raise

class ExtractedSkills(BaseModel):
    skills: List[str] = PydanticField(description="List of technical keywords extracted from the resume, in lowercase.")

@asynccontextmanager
async def lifespan(app:FastAPI):
  basellm=ChatGroq(model='openai/gpt-oss-120b')
  app.state.llm=basellm.with_structured_output(ExtractedSkills)
  app.state.messageSesh=aiohttp.ClientSession()
  yield
  app.state.llm=None
  await app.state.messageSesh.close()



app=FastAPI(title="User Service",summary='provides all the features related to seekers',lifespan=lifespan)

@app.get('/health-check',status_code=status.HTTP_200_OK,summary='Check if the service is live')
async def healthCheck():
  return {"service":"seeker_service","status":"live"}

@app.get('/seekers',summary='endpoint to get all registered seekers on the platform',description='all job seekers')
def allSeekers(session:SessionDep,search:List[str]|None=Query(default=None)):
  if search is not None:
     seekers=session.exec(select(Seeker).where(cast(Seeker.strengths, JSONB).has_any(array(search)))
        ).fetchall()
     storage=[{"id":seeker.id,"name":seeker.name,"strengths":seeker.strengths,"resume_path":seeker.resume_path,"user_id":seeker.user_id,"email":seeker.email,"resume_processing_status":seeker.resume_processing_status} for seeker in seekers]
     return storage  
  seekers=session.exec(select(Seeker)).all()
  storage=[{"id":seeker.id,"name":seeker.name,"strengths":seeker.strengths,"resume_path":seeker.resume_path,"user_id":seeker.user_id,"email":seeker.email,"resume_processing_status":seeker.resume_processing_status} for seeker in seekers]
  return storage

@app.get('/seeker',summary='endpoint to get one specific registered seeker on the platform',description='specific registered seeker based on id',status_code=status.HTTP_200_OK)
def oneSeeker(session:SessionDep,id:int):
  seeker=session.get(Seeker,id)  #does not raise an error if not found
  if seeker is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="user not found")
  return {"id":seeker.id,"name":seeker.name,"strengths":seeker.strengths,"resume_path":seeker.resume_path,"email":seeker.email,"resume_processing_status":seeker.resume_processing_status}

@app.get('/resumeDownload',summary="Get a short-lived resume download URL")
def resumeDownload(id:int,session:SessionDep,user:dict=Depends(RoleCheck(['seeker','recruiter','staffing']))):
  seeker=session.get(Seeker,id)
  if seeker is None or not seeker.resume_path:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="Resume not found")
  if user.get("role")=="seeker" and seeker.user_id!=user.get("id"):
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,detail="You can only view your own resume")
  try:
    storage=resume_storage_client()
    try:
      storage.head_object(Bucket=RESUME_BUCKET,Key=seeker.resume_path)
    except ClientError as storage_error:
      error_code=str(storage_error.response.get("Error",{}).get("Code",""))
      if error_code not in {"404","NoSuchKey","NotFound"}:
        raise
      old_path=seeker.resume_path
      if not os.path.isfile(old_path):
        raise HTTPException(status_code=status.HTTP_410_GONE,detail="The saved resume key does not exist in Neon Object Storage") from storage_error
      new_object_key=None
      try:
        with open(old_path,"rb") as legacy_resume:
          new_object_key=upload_resume_object(seeker.user_id,legacy_resume.read())
        seeker.resume_path=new_object_key
        session.commit()
        session.refresh(seeker)
        try:
          os.remove(old_path)
        except OSError:
          logger.warning("Could not remove legacy resume file %s after migration",old_path)
        storage=resume_storage_client()
      except Exception as error:
        session.rollback()
        if new_object_key:
          try:
            delete_resume_object(new_object_key)
          except Exception:
            logger.exception("Could not remove unreferenced migrated resume object %s",new_object_key)
        logger.exception("Could not migrate legacy resume for seeker %s",id)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,detail="Could not move the resume to object storage") from error
    url=storage.generate_presigned_url(
      "get_object",
      Params={"Bucket":RESUME_BUCKET,"Key":seeker.resume_path,"ResponseContentType":"application/pdf","ResponseContentDisposition":"inline; filename=resume.pdf"},
      ExpiresIn=300,
    )
    return {"url":url,"expires_in":300}
  except HTTPException:
    raise
  except Exception as error:
    logger.exception("Could not generate resume download URL for seeker %s",id)
    raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,detail="Could not prepare resume download") from error
# used by auth to get the seeker id 
@app.get('/authSeeker',summary='endpoint to get one specific registered seeker on the platform',description='specific registered seeker based on id')
def authSeeker(session:SessionDep,id:int):

  seeker=session.exec(select(Seeker).where(Seeker.user_id == id)).first()  #does not raise an error if not found
  if seeker is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="user not found")
  return {"id":seeker.id,"name":seeker.name,"strengths":seeker.strengths,"resume_path":seeker.resume_path,"email":seeker.email}

def workPipeline(object_key,id):
  temporary_path=None
  try:
    temporary_path=download_resume_to_tempfile(object_key)
    loader=PyPDFLoader(temporary_path)
    docs=loader.load()
    splitter=RecursiveCharacterTextSplitter(chunk_size=300,chunk_overlap=30)
    splits=splitter.split_documents(docs)
    # embedding = HuggingFaceEmbeddings(
    # model_name="sentence-transformers/all-MiniLM-L6-v2",
    # model_kwargs={"device": "cpu"},  # Change to "cuda" if you have an NVIDIA GPU
    # encode_kwargs={"normalize_embeddings": True},

    # db=FAISS.from_documents(splits,embedding)
    # # print('i am here')
    # ret=db.as_retriever(k=10)
    template=ChatPromptTemplate.from_messages(
    [('system','do not hallucinate and only use the {context} as ur sole knowledge base and the main task is to parse the given documents and extract technical keywords from the resume docs example list ["java","python","javascript"], even if u find anything remotely similar to these words for example reactjs is react and react is reactjs capital or small letter doesnt matter but the final words parsed should all be small and also look for sections like "Technical Skills" or "Tech Stack" which already has all the skills listed'),
    ("user","{input}")]
    )
    # print('i am here2')
    chain = (
        {
            "context": RunnableLambda(lambda _: format_docs(splits)),
            "input": RunnablePassthrough(),
        }
        | template
        | app.state.llm
    )
    structured_data: ExtractedSkills = chain.invoke("Extract all technical skills, including programming languages, frameworks, libraries, databases, cloud platforms, DevOps tools, and version control systems. But do not include side headings all the things extracted should be individual strings")

    if not structured_data or not hasattr(structured_data,'skills'):
      raise ValueError("Groq did not return structured resume skills")
    strengths=structured_data.skills
    with Session(engine) as session:
      seeker=session.get(Seeker,id)
      if seeker:
        seeker.strengths=strengths
        seeker.resume_processing_status="completed"
        session.commit()
        session.refresh(seeker)
  except Exception:
    logger.exception("Resume processing failed for seeker id %s",id)
    try:
      with Session(engine) as session:
        seeker=session.get(Seeker,id)
        if seeker:
          seeker.resume_processing_status="failed"
          session.commit()
    except Exception:
      logger.exception("Could not mark resume processing as failed for seeker id %s",id)
  finally:
    if temporary_path and os.path.exists(temporary_path):
      os.remove(temporary_path)



def format_docs(docs):
    return "\n\n".join(doc.page_content for doc in docs)
# make the whole process of just chunking and processing of resume a background task
@app.post('/registerSeeker',summary='endpoint to create user',description='resume can be added after creation')
async def createSeeker(session:SessionDep,back:BackgroundTasks,resume:UploadFile=File(None),user:dict=Depends(RoleCheck(['seeker']))):
  object_key=None
  if resume:
    if not resume.filename or not resume.filename.lower().endswith(".pdf"):
      raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="Please upload a PDF resume")
    content=await resume.read()
    if not content:
      raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="The uploaded resume is empty")
    object_key=await run_in_threadpool(upload_resume_object,user.get("id"),content)
  seeker=Seeker(name=user.get('name'),email=user.get('email'),user_id=user.get('id'),strengths=[],resume_path=object_key)
  def Save():
    session.add(seeker)
    session.commit()
    session.refresh(seeker)
  try:
    await run_in_threadpool(Save)
  except Exception:
    session.rollback()
    if object_key:
      try:
        await run_in_threadpool(delete_resume_object,object_key)
      except Exception:
        logger.exception("Could not remove unreferenced resume object %s",object_key)
    raise
  if object_key:
    back.add_task(workPipeline,object_key,seeker.id)
  return seeker
  # except:
  #   raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="something went wrong try again")

  # start the update for the resume and the workflow should be copied or not and also as of now the latest resume is given everything else is out of scope 

@app.put('/updateResume',summary="endpoint to update the resume",description="update the current resume with the latest one")
async def updateResume(session:SessionDep,back:BackgroundTasks,resume:UploadFile=File(None),user:dict=Depends(RoleCheck(['seeker']))):
  person = session.exec(select(Seeker).where(Seeker.user_id==user.get('id'))).first()
  if person is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="User not found")
  if resume is None:
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="upload resume ...")
  if not resume.filename or not resume.filename.lower().endswith(".pdf"):
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="Please upload a PDF resume")
  content=await resume.read()
  if not content:
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="The uploaded resume is empty")
  object_key=await run_in_threadpool(upload_resume_object,person.user_id,content)
  old_object_key=person.resume_path if person.resume_path and person.resume_path.startswith("resumes/") else None
  old_legacy_path=person.resume_path if person.resume_path and not old_object_key and os.path.isfile(person.resume_path) else None
  person.resume_processing_status="processing"
  person.strengths=[]
  person.resume_path=object_key
  try:
    def Save():
      session.commit()
      session.refresh(person)
    await run_in_threadpool(Save)
  except Exception:
    session.rollback()
    try:
      await run_in_threadpool(delete_resume_object,object_key)
    except Exception:
      logger.exception("Could not remove unreferenced resume object %s",object_key)
    raise
  if old_object_key and old_object_key!=object_key:
    try:
      await run_in_threadpool(delete_resume_object,old_object_key)
    except Exception:
      logger.exception("Could not delete previous resume object %s",old_object_key)
  if old_legacy_path:
    try:
      os.remove(old_legacy_path)
    except OSError:
      logger.exception("Could not delete previous local resume %s",old_legacy_path)
  back.add_task(workPipeline,object_key,person.id)
  return person

# update the user details other than resume.
@app.put("/seekerUpdate",summary="endpoint to update the seeker profile",description="update endpoint, but not be used directly as the seeker depends on the auth_service,to maintain consistency.")
def seekerUpdate(session:SessionDep,id:int,user:SeekerUpdate,man:dict=Depends(RoleCheck(["seeker"]))):
  try:
    person=session.get(Seeker,id)
    if user.email is not None:
      person.email=user.email
    if user.name is not None:
      person.name=user.name
    session.commit()
    return True
  except Exception as e:
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail="something went wrong please try again")  

#start top recommended jobs based on the strengths and the key word match of the score to the seekers!!! 
#job search based on keywords
@app.get('/jobSearchKey',status_code=status.HTTP_200_OK)
async def jobSearch(session:SessionDep,keywords:List[str]|None=Query(default=None)):
  async with app.state.messageSesh.get(f'{RECRUITER_SERVICE_URL}/postings',params={"keywords":keywords}) as resp:
    response=await resp.json()
  return response  



#initial plan -> for deletion there should be two way check that is for a seeker to delete there must be no active applications and the seeker should be deleted first and after the user in the main auth service, as if not i should figure out a way to deal with orphan seekers with no user_id which is not my concern as of now ,so two way check it is !

# now -> Enterprise platforms almost never use hard deletes for profiles that have application history. Instead, they use a process called Anonymisation (or Pseudonymisation).

#this endpoint shouldnt call the all applications endpoint for the active application check as that endpoint will later be used by candidates to see their active applications and i plan to create a new endpoint in the application service for this check
#DISTRIBUTED TRANSACTION!!! -> local roll backs cannot undo the changes in another service where the chnages have already been committed , Solution -> order of operations
@app.delete('/deleteSeeker',summary="delete ur profile",description="endpoint to delete a seeker profile, only if there is no active application")
async def deleteSeeker(request:Request,session:SessionDep,user:dict=Depends(RoleCheck(['seeker']))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  chap=session.exec(select(Seeker).where(Seeker.user_id==user.get('id'))).first()
  if chap is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="user not found")
  async with app.state.messageSesh.get(f'{APPLICATION_SERVICE_URL}/checkBulk',params={"cand_id":chap.id},headers=internal_headers) as resp:
    application=await resp.json()
  if application:
    raise HTTPException(status_code=status.HTTP_406_NOT_ACCEPTABLE,detail="cannot delete profile when a application is active") 
  else:
     async with app.state.messageSesh.delete(f'{AUTH_SERVICE_URL}/deleteUser',params={'id':chap.user_id},headers=internal_headers) as resp:
               if resp.status != 200:
                 raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,detail="operation failed")
               done =await resp.json()
  if not done:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Auth deletion returned false")             
   
  if done:
    async with app.state.messageSesh.put(f'{APPLICATION_SERVICE_URL}/statusWithdrawerBulk',params={"cand_id":chap.id},headers=internal_headers) as resp:
          green=await resp.json()

    if not green:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Application withdrawal returned false")      
    if green:
      old_object_key=chap.resume_path if chap.resume_path and chap.resume_path.startswith("resumes/") else None
      old_legacy_path=chap.resume_path if chap.resume_path and not old_object_key and os.path.isfile(chap.resume_path) else None
      chap.email=F"anonymous{chap.id}@gmail.com"
      chap.resume_path=None
      chap.user_id=None
      chap.strengths=[]    
      chap.name="anonymous"
      def Save():
        session.commit()
        return "Resume has been deleted, can now delete your main profile with us."
      message=await run_in_threadpool(Save)
      if old_object_key:
        try:
          await run_in_threadpool(delete_resume_object,old_object_key)
        except Exception:
          logger.exception("Could not delete resume object during seeker anonymization: %s",old_object_key)
      if old_legacy_path:
        try:
          os.remove(old_legacy_path)
        except OSError:
          logger.exception("Could not delete legacy resume during seeker anonymization: %s",old_legacy_path)
      return message

# single application withdrawal
@app.put('/withdraw',summary="endpoint to with draw an application",description="withdraw an application based on application id")
async def appWithdraw(request:Request,session:SessionDep,app_id:int,user:dict=Depends(RoleCheck(['seeker']))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  seeker=session.exec(select(Seeker).where(Seeker.user_id==user.get('id'))).first()
  if not seeker:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="seeker profile not found,first create a seeker profile with your resume to access this service")
  async with app.state.messageSesh.get(f'{APPLICATION_SERVICE_URL}/application',params={"id":app_id}) as resp:
    body=await resp.json()
  if body.get('cand_id') != seeker.id:
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,detail="you are only allowed to with draw your application, not your peers.")
  async with app.state.messageSesh.put(f"{APPLICATION_SERVICE_URL}/statusWithdrawerSingle",params={"id":app_id},headers=internal_headers) as resp:
    response_data = await resp.json()
        
    if resp.status != 200:
          
      error_detail = response_data.get('detail', 'An error occurred during application processing.')
      raise HTTPException(status_code=resp.status, detail=error_detail)
            
    reply = response_data

  return reply  


#create some kind of job metric public endpoint or an endpoint that a seeker can see just how many applicants have applied for a job, where the applicant can only see the metric count and nothing else

@app.get('/comptetion',summary="get the job metrics",description="no of applicants that applied to a specific job")
async def seekerComp(request:Request,job_id:int,user:dict=Depends(RoleCheck(['seeker']))):
  auth_token=request.headers.get("Authorization")
  internal_headers={"Authorization":auth_token} if auth_token else {}
  async with app.state.messageSesh.get(f"{APPLICATION_SERVICE_URL}/metrics",params={"job_id":job_id},headers=internal_headers) as resp:
    num = await resp.json()

  return f"Number of applicants {num}"  


#also a way for applicants to see their progress
@app.get('/progress',summary="endpoint to view progress",description="get progress of where a seeker application in the interview process, based on application_id")
async def appProgress(session:SessionDep,application_id:int,user:dict=Depends(RoleCheck(['seeker']))):
  person=session.exec(select(Seeker).where(Seeker.user_id==user.get('id'))).first()
  if person is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="user not found, if you don't have a profile with us yet,please create to start using this feature.")
  async with app.state.messageSesh.get(f'{APPLICATION_SERVICE_URL}/application',params={"id":application_id}) as resp:
     body = await resp.json()
  if body.get('cand_id') != person.id:
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,detail="you are only allowed to view your applications.")
  if body.get("status") == "rejected":
    return "your application has been rejected"
  if body.get("status") == "selected":
      return "your application has been selected"
  if body.get("status") == "withdraw":
    return "you withdrew your application"
  
  async with app.state.messageSesh.get(f'{RECRUITER_SERVICE_URL}/posting',params={"id":body.get('job_id')}) as resp:
    job = await resp.json()
  rounds=job.get('rounds')
  curr=body.get('current_round')
  if curr is None and body.get("status")=="submitted":
    return "submitted still not yet reviewed"
  
  if len(rounds)>curr and body.get('status')=="reviewed":
    return rounds[curr]

  if curr >= len(rounds):
        return "all rounds completed, awaiting final decision"

@app.get("/myapplications",status_code=status.HTTP_200_OK)
async def myApplications(request:Request,session:SessionDep,user:dict=Depends(RoleCheck(["seeker"]))):
   auth_token=request.headers.get("Authorization")
   internal_headers={"Authorization":auth_token} if auth_token else {}
   query=select(Seeker).where(Seeker.user_id==user.get("id"))
   green = await run_in_threadpool(session.exec,query)
   if green:
      person=green.first()
      async with app.state.messageSesh.get(f"{APPLICATION_SERVICE_URL}/applications",params={"cand_id":person.id},headers=internal_headers) as resp:
            apps= await resp.json()
            if resp.status!=200:
               raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="no applications were found")
      
            return apps
   else:
      raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="User doesn't exist")
      
  
  

  
       


  
  


