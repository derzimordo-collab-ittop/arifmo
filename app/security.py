import hashlib, secrets, time, re
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from itsdangerous import URLSafeTimedSerializer, BadSignature
import httpx

hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
EMAIL = re.compile(r'^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$')

def normalize_email(value):
    value = value.strip().casefold()
    if len(value)>254 or not EMAIL.fullmatch(value): raise ValueError('Введите корректную электронную почту')
    return value

def digest(token): return hashlib.sha256(token.encode()).hexdigest()
def now(): return int(time.time())
def new_token(): return secrets.token_urlsafe(32)
def verify_password(encoded, value):
    try: return hasher.verify(encoded, value)
    except (VerificationError, InvalidHashError): return False

def send_verification(settings, user):
    token = URLSafeTimedSerializer(settings.secret_key, salt='email-v1').dumps({'id':user.id,'email':user.email})
    url = f'{settings.public_url}/verify?token={token}'
    response = httpx.post('https://api.resend.com/emails', headers={'Authorization': f'Bearer {settings.resend_api_key}'}, json={'from':settings.email_from,'to':[user.email],'subject':'Арифмо — подтверждение почты','text':f'Подтвердите электронную почту для Арифмо: {url}\nСсылка действует 24 часа. Если вы не регистрировались, проигнорируйте письмо.'}, timeout=10)
    response.raise_for_status()
