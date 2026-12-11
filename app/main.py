from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
import logging, secrets
from fastapi import FastAPI, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError
from itsdangerous import URLSafeTimedSerializer, BadSignature
from .config import Settings
from .db import Base, User, Skill, Exercise, LoginSession, RateLimit, make_db
from .learning import OPS, SYMBOLS, LEVELS, DIAGNOSTIC, generate, placement, adapt
from .security import normalize_email, digest, now, new_token, hasher, verify_password, send_verification

STATIC = Path(__file__).parent / 'static'
COOKIE = 'arithmo_session'
DURATION = 7*86400
log = logging.getLogger(__name__)

class Register(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(min_length=1,max_length=50)
    password: str = Field(min_length=8,max_length=128)
class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)
class Next(BaseModel):
    mode: str = 'train'
    op: str = 'mix'
class Answer(BaseModel):
    id: str = Field(min_length=32,max_length=32)
    answer: StrictInt = Field(ge=-1000000,le=1000000)


def create_app(settings=None):
    settings = settings or Settings()
    if settings.production and (len(settings.secret_key)<32 or settings.database_url.startswith('sqlite')):
        raise RuntimeError('Production requires SECRET_KEY (32+ characters) and DATABASE_URL (PostgreSQL).')
    if settings.verify_email and (len(settings.secret_key)<32 or (settings.production and not settings.public_url.startswith('https://'))):
        raise RuntimeError('Email verification needs SECRET_KEY and correct PUBLIC_URL.')
    engine, Session = make_db(settings.database_url)
    dummy_hash = hasher.hash(secrets.token_urlsafe(24))
    @asynccontextmanager
    async def lifespan(app):
        Base.metadata.create_all(engine)
        yield
        engine.dispose()
    app = FastAPI(title='Арифмо API', lifespan=lifespan, docs_url=None if settings.production else '/docs', redoc_url=None)
    app.mount('/static', StaticFiles(directory=STATIC), name='static')

    @app.middleware('http')
    async def safety(request, call_next):
        if request.method not in ('GET','HEAD','OPTIONS'):
            # Browser cross-site requests are rejected; API clients without Origin are allowed.
            origin = request.headers.get('origin')
            host = request.headers.get('host','')
            if origin and (urlsplit(origin).netloc != host or urlsplit(origin).scheme not in ('http','https')):
                return JSONResponse({'detail':'Недопустимый источник запроса'},403)
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return JSONResponse({'detail':'Недопустимый источник запроса'},403)
            if not request.headers.get('content-type','').startswith('application/json'):
                return JSONResponse({'detail':'Ожидается JSON'},415)
        response = await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        if request.url.path.startswith('/api') or request.url.path=='/verify': response.headers['Cache-Control']='no-store'
        return response

    def db():
        with Session() as s:
            try: yield s
            finally: s.rollback()
    def current(request: Request, s=Depends(db)):
        if engine.dialect.name=='sqlite': s.connection().exec_driver_sql('BEGIN IMMEDIATE')
        raw=request.cookies.get(COOKIE,'')
        row=s.get(LoginSession,digest(raw)) if raw else None
        if not row or row.expires <= now(): raise HTTPException(401,'Войдите в аккаунт')
        # Serialise changes per learner on PostgreSQL.
        user=s.scalar(select(User).where(User.id==row.user_id).with_for_update())
        if not user: raise HTTPException(401,'Войдите в аккаунт')
        return user
    def learner(user=Depends(current)):
        if settings.verify_email and not user.verified: raise HTTPException(403,'Подтвердите электронную почту')
        return user
    def limit(s, request, category, maximum, seconds):
        ip=request.client.host if request.client else 'unknown'
        # On Render use the last forwarded address (edge appends client address).
        if settings.production and request.headers.get('x-forwarded-for'):
            ip=request.headers['x-forwarded-for'].split(',')[-1].strip()
        key=category+':'+digest(ip)
        row=s.scalar(select(RateLimit).where(RateLimit.key==key).with_for_update())
        t=now()
        if not row: s.add(RateLimit(key=key,count=1,until=t+seconds))
        elif row.until<=t: row.count=1; row.until=t+seconds
        elif row.count>=maximum: raise HTTPException(429,'Слишком много попыток. Попробуйте позже.')
        else: row.count+=1
        try: s.commit()
        except IntegrityError:
            s.rollback(); raise HTTPException(429,'Повторите запрос чуть позже')
    def set_session(s, user, response, request):
        old=request.cookies.get(COOKIE)
        if old: s.execute(delete(LoginSession).where(LoginSession.token==digest(old)))
        s.execute(delete(LoginSession).where(LoginSession.expires<=now()))
        raw=new_token(); s.add(LoginSession(token=digest(raw),user_id=user.id,expires=now()+DURATION)); s.commit()
        response.set_cookie(COOKIE,raw,max_age=DURATION,httponly=True,secure=settings.production,samesite='lax',path='/')
    def email_attempt(s,user):
        if not settings.verify_email or user.verified: return True
        if now()-user.last_email<60: return False
        user.last_email=now(); s.commit()
        try: send_verification(settings,user); return True
        except Exception:
            log.warning('Email delivery failed for user %s',user.id); return False
    def profile(s,user):
        skills=s.scalars(select(Skill).where(Skill.user_id==user.id)).all()
        total=sum(x.attempts for x in skills); correct=sum(x.correct for x in skills)
        return {'name':user.name,'email':user.email,'verified':user.verified,'verification_required':settings.verify_email and not user.verified,
                'diagnostic_done':user.diagnostic_done,'diagnostic_count':user.diagnostic_count,'diagnostic_total':len(DIAGNOSTIC),
                'level':round(sum(x.level for x in skills)/4,1),'attempts':total,'correct':correct if user.diagnostic_done else None,'accuracy':round(correct/total*100) if total and user.diagnostic_done else None,
                'skills':[{'op':x.op,'name':OPS[x.op],'symbol':SYMBOLS[x.op],'level':x.level,'level_name':LEVELS[x.level-1],'attempts':x.attempts,'correct':x.correct if user.diagnostic_done else None,'window':x.window} for x in sorted(skills,key=lambda x:list(OPS).index(x.op))]}
    def public_question(e,user):
        return {'id':e.id,'mode':e.mode,'op':e.op,'level':e.level,'expression':f'{e.a} {SYMBOLS[e.op]} {e.b}', 'diagnostic_count':user.diagnostic_count,'diagnostic_total':len(DIAGNOSTIC)}

    @app.get('/')
    def home(): return FileResponse(STATIC/'index.html',headers={'Cache-Control':'no-cache'})
    @app.get('/health')
    def health(): return {'status':'ok'}
    @app.post('/api/register')
    def register(data:Register, request:Request, response:Response,s=Depends(db)):
        limit(s,request,'register',8,3600)
        try: email=normalize_email(data.email)
        except ValueError as exc: raise HTTPException(400,str(exc))
        name=data.name.strip()
        if not name: raise HTTPException(400,'Введите имя')
        user=User(email=email,name=name,password=hasher.hash(data.password),verified=False,created=now())
        s.add(user)
        try:
            s.flush(); s.add_all([Skill(user_id=user.id,op=op) for op in OPS]); s.commit()
        except IntegrityError:
            s.rollback(); raise HTTPException(409,'Не удалось зарегистрироваться. Попробуйте войти.')
        set_session(s,user,response,request)
        return {'profile':profile(s,user),'email_sent':email_attempt(s,user)}
    @app.post('/api/login')
    def login(data:Login, request:Request,response:Response,s=Depends(db)):
        limit(s,request,'login',20,900)
        try: email=normalize_email(data.email)
        except ValueError: email=''
        user=s.scalar(select(User).where(User.email==email))
        if not verify_password(user.password if user else dummy_hash,data.password) or not user:
            raise HTTPException(401,'Неверная почта или пароль')
        set_session(s,user,response,request); return {'profile':profile(s,user)}
    @app.post('/api/logout')
    def logout(request:Request,response:Response,s=Depends(db)):
        raw=request.cookies.get(COOKIE)
        if raw: s.execute(delete(LoginSession).where(LoginSession.token==digest(raw))); s.commit()
        response.delete_cookie(COOKIE,path='/',secure=settings.production,httponly=True,samesite='lax'); return {'ok':True}
    @app.get('/api/me')
    def me(user=Depends(current),s=Depends(db)): return profile(s,user)
    @app.post('/api/resend')
    def resend(user=Depends(current),s=Depends(db)):
        if not settings.verify_email or user.verified: return {'ok':True}
        if not email_attempt(s,user): raise HTTPException(429,'Письмо не отправлено. Повторите через минуту.')
        return {'ok':True}
    @app.get('/verify')
    def verify(token:str,s=Depends(db)):
        if not settings.verify_email: return RedirectResponse('/?verify=disabled',303)
        try:
            data=URLSafeTimedSerializer(settings.secret_key,salt='email-v1').loads(token,max_age=86400)
            user=s.get(User,data['id'])
            if not user or user.email!=data['email']: raise ValueError()
            user.verified=True; s.commit()
        except (BadSignature,ValueError,KeyError,TypeError): return RedirectResponse('/?verify=invalid',303)
        return RedirectResponse('/?verify=ok',303)
    @app.post('/api/next')
    def next_question(data:Next,user=Depends(learner),s=Depends(db)):
        if data.mode not in ('diagnostic','train') or data.op not in (*OPS,'mix'): raise HTTPException(400,'Неизвестный режим')
        if data.mode=='diagnostic':
            if user.diagnostic_done: return {'finished':True,'profile':profile(s,user)}
            op,level=DIAGNOSTIC[user.diagnostic_count]
        else:
            if not user.diagnostic_done: raise HTTPException(409,'Сначала пройдите диагностику')
            op=data.op; level=None
        pending=s.scalars(select(Exercise).where(Exercise.user_id==user.id,Exercise.correct.is_(None),Exercise.canceled.is_(False))).all()
        for e in pending:
            if e.mode==data.mode and (op==e.op or op=='mix'): return public_question(e,user)
        for e in pending: e.canceled=True
        if data.mode=='train':
            skills=s.scalars(select(Skill).where(Skill.user_id==user.id)).all()
            skill=min(skills,key=lambda x:(x.attempts,x.level,list(OPS).index(x.op))) if op=='mix' else next(x for x in skills if x.op==op)
            op,level=skill.op,skill.level
        a,b,expected=generate(op,level)
        e=Exercise(id=secrets.token_hex(16),user_id=user.id,mode=data.mode,op=op,level=level,a=a,b=b,expected=expected,created=now())
        s.add(e); s.commit(); return public_question(e,user)
    @app.post('/api/answer')
    def answer(data:Answer,user=Depends(learner),s=Depends(db)):
        e=s.scalar(select(Exercise).where(Exercise.id==data.id,Exercise.user_id==user.id).with_for_update())
        if not e or e.canceled: raise HTTPException(404,'Задание не найдено')
        if e.correct is not None: raise HTTPException(409,'Ответ уже принят')
        e.answer=data.answer; e.correct=e.expected==data.answer
        skill=s.scalar(select(Skill).where(Skill.user_id==user.id,Skill.op==e.op)); before=skill.level
        skill.attempts+=1; skill.correct+=int(e.correct)
        if e.mode=='diagnostic':
            user.diagnostic_count+=1
            if user.diagnostic_count==len(DIAGNOSTIC):
                rows=s.scalars(select(Exercise).where(Exercise.user_id==user.id,Exercise.mode=='diagnostic',Exercise.correct.is_not(None))).all()
                for item in s.scalars(select(Skill).where(Skill.user_id==user.id)).all():
                    item.level=placement([(r.level,r.correct) for r in rows if r.op==item.op]); item.window=''
                user.diagnostic_done=True
        else: skill.level,skill.window=adapt(skill.level,skill.window,e.correct)
        s.commit()
        # Do not reveal diagnostic answers until the test ends; avoids coaching during assessment.
        return {'correct':e.correct if e.mode=='train' else None,'expected':e.expected if e.mode=='train' else None,'level_before':before,'level_after':skill.level,'finished':e.mode=='diagnostic' and user.diagnostic_done,'profile':profile(s,user)}
    @app.get('/api/history')
    def history(user=Depends(learner),s=Depends(db)):
        rows=s.scalars(select(Exercise).where(Exercise.user_id==user.id,Exercise.correct.is_not(None)).order_by(Exercise.created.desc(),Exercise.id.desc()).limit(30)).all()
        return [{'expression':f'{e.a} {SYMBOLS[e.op]} {e.b}','answer':e.answer,'expected':e.expected,'correct':e.correct,'mode':e.mode,'level':e.level,'created':e.created} for e in rows if e.mode=='train' or user.diagnostic_done]
    return app

app=create_app()
