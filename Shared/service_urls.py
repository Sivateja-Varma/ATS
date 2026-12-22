import os


SEEKER_SERVICE_URL = os.getenv(
    "SEEKER_SERVICE_URL", "https://seeker-ys3w.onrender.com"
).rstrip("/")
RECRUITER_SERVICE_URL = os.getenv(
    "RECRUITER_SERVICE_URL", "https://recruiter-pddl.onrender.com"
).rstrip("/")
APPLICATION_SERVICE_URL = os.getenv(
    "APPLICATION_SERVICE_URL", "https://application-393v.onrender.com"
).rstrip("/")
AUTH_SERVICE_URL = os.getenv(
    "AUTH_SERVICE_URL", "https://auth-vrjb.onrender.com"
).rstrip("/")
