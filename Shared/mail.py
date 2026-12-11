from fastapi_mail import FastMail, MessageSchema, ConnectionConfig, MessageType
from pydantic import EmailStr, BaseModel
from typing_extensions import TypedDict,List
from dotenv import load_dotenv
import os
load_dotenv()


class EmailSchema(BaseModel):
    email: List[EmailStr]


conf = ConnectionConfig(
    MAIL_USERNAME = "jampanasivatejavarma@gmail.com",
    MAIL_PASSWORD = os.getenv('mail_pass'),
    MAIL_FROM = "jampanasivatejavarma@gmail.com",
    MAIL_PORT = 587,
    MAIL_SERVER = "smtp.gmail.com",
    MAIL_FROM_NAME="ATS-SPARK",
    MAIL_STARTTLS = True,
    MAIL_SSL_TLS = False,
    USE_CREDENTIALS = True,
    VALIDATE_CERTS = True
)


async def send_email(email: List[str],name:str|None=None,role:str|None=None,status:str|None=None,client:str|None=None):
    if status is not None:
        if status == "submitted":
                html = F"""<p>thanks for applying to {client} for the role of {role}, our team of recruiters wil see to it that the proccess is swift.</p> """
        if status == "selected":
             html = F"""<p>congragulations {name}, you have been selected for the {role} in {client}.You will recieve the offer letter shortly.</p> """
        if status == "withdraw":
                     html = F"""<p>{name} your application has been withdrawn from {client} for the role of {role} successfully.</p> """   
        if status == "rejected":
                             html = F"""<p>sorry{name} your application wasn't considered, Please apply again to {client}.</p> """
        if status == "reviewed":
                            html = F"""<p>you have cleared the last round {name}, please prepare for the next round .</p> """                                    

    message = MessageSchema(
        subject="Application Successfull",
        recipients=email,
        body=html,
        subtype=MessageType.html)

    fm = FastMail(conf)
    await fm.send_message(message)
    return {"message":"welcome email has been sent"}