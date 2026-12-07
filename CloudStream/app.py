import os, sqlite3, uuid, hashlib, hmac, secrets, time, json, base64, subprocess, tempfile, shutil
from pathlib import Path
from datetime import datetime, timezone
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends, Header
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

ROOT=Path(__file__).parent
DATA=Path(os.getenv('DATA_DIR',str(ROOT/'data'))); DATA.mkdir(parents=True,exist_ok=True)
MEDIA=DATA/'media'; MEDIA.mkdir(exist_ok=True)
SECRET=os.getenv('APP_SECRET') or secrets.token_hex(32)
CLOUD=bool(os.getenv('COSMOS_CONNECTION_STRING'))
if CLOUD:
    if not os.getenv('APP_SECRET') or not os.getenv('AZURE_STORAGE_CONNECTION_STRING'): raise RuntimeError('Cloud requires shared secret and storage')
    from azure.cosmos import CosmosClient, PartitionKey
    from azure.cosmos.exceptions import CosmosResourceExistsError, CosmosResourceNotFoundError
    from azure.storage.blob import BlobServiceClient, ContentSettings, generate_blob_sas, BlobSasPermissions
    from datetime import timedelta
    db=CosmosClient.from_connection_string(os.environ['COSMOS_CONNECTION_STRING']).create_database_if_not_exists('cloudstream')
    store=db.create_container_if_not_exists(id='records',partition_key=PartitionKey(path='/kind'))
    blobs=BlobServiceClient.from_connection_string(os.environ['AZURE_STORAGE_CONNECTION_STRING'])
    bucket=blobs.get_container_client('videos')
    from azure.core.exceptions import ResourceExistsError
    try: bucket.create_container()
    except ResourceExistsError: pass
else:
    with sqlite3.connect(DATA/'app.db') as c: c.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, body TEXT, PRIMARY KEY(kind,id))')

def get(kind,id):
    if CLOUD:
        try: return store.read_item(id,partition_key=kind)
        except CosmosResourceNotFoundError: return None
    with sqlite3.connect(DATA/'app.db') as c:
        row=c.execute('SELECT body FROM records WHERE kind=? AND id=?',(kind,id)).fetchone()
    return json.loads(row[0]) if row else None

def put(item):
    try:
        if CLOUD: store.create_item(item)
        else:
            with sqlite3.connect(DATA/'app.db') as c: c.execute('INSERT INTO records VALUES (?,?,?)',(item['kind'],item['id'],json.dumps(item)))
    except (CosmosResourceExistsError if CLOUD else sqlite3.IntegrityError): raise HTTPException(409,'Already exists')

def records(kind,offset=0,limit=20):
    if CLOUD: return list(store.query_items(query='SELECT * FROM c WHERE c.kind=@k ORDER BY c.created DESC OFFSET @o LIMIT @l',parameters=[{'name':'@k','value':kind},{'name':'@o','value':offset},{'name':'@l','value':limit}],partition_key=kind))
    with sqlite3.connect(DATA/'app.db') as c: return [json.loads(r[0]) for r in c.execute('SELECT body FROM records WHERE kind=? ORDER BY json_extract(body,\'$.created\') DESC LIMIT ? OFFSET ?',(kind,limit,offset))]

def stamp(): return datetime.now(timezone.utc).isoformat()
def b64(b): return base64.urlsafe_b64encode(b).decode().rstrip('=')
def token(user):
    head=b64(b'{"alg":"HS256","typ":"JWT"}'); body=b64(json.dumps({'sub':user,'exp':int(time.time())+3600}).encode()); msg=head+'.'+body
    return msg+'.'+b64(hmac.digest(SECRET.encode(),msg.encode(),'sha256'))
def auth(authorization:str=Header(default='')):
    try:
        h,p,s=authorization.removeprefix('Bearer ').split('.'); assert hmac.compare_digest(s,b64(hmac.digest(SECRET.encode(),(h+'.'+p).encode(),'sha256'))); claims=json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4))); assert claims['exp']>time.time(); return claims['sub']
    except Exception: raise HTTPException(401,'Please sign in')
def pw(password,salt): return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
class Credentials(BaseModel):
    username:str=Field(min_length=3,max_length=40,pattern=r'^[a-zA-Z0-9_]+$')
    password:str=Field(min_length=8,max_length=128)
class Comment(BaseModel):
    text:str=Field(min_length=1,max_length=500)
app=FastAPI(title='CloudStream')
@app.get('/api/health')
def health(): return {'status':'ok','storage':'azure' if CLOUD else 'local','instance':os.getenv('HOSTNAME','local')}
@app.post('/api/register',status_code=201)
def register(c:Credentials):
    u=c.username.lower(); salt=secrets.token_hex(16); put({'kind':'user','id':u,'salt':salt,'password':pw(c.password,salt),'created':stamp()}); return {'token':token(u),'username':u}
@app.post('/api/login')
def login(c:Credentials):
    u=c.username.lower(); r=get('user',u)
    if not r or not hmac.compare_digest(r['password'],pw(c.password,r['salt'])): raise HTTPException(401,'Invalid credentials')
    return {'token':token(u),'username':u}
@app.get('/api/videos')
def feed(offset:int=0,limit:int=12): return records('video',max(0,offset),min(50,max(1,limit)))
@app.get('/api/videos/{id}')
def single_video(id:str):
    item=get('video',id)
    if not item: raise HTTPException(404)
    return item
@app.post('/api/videos',status_code=201)
def upload(title:str=Form(...,min_length=1,max_length=100),description:str=Form('',max_length=500),file:UploadFile=File(...),user:str=Depends(auth)):
    id=uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as d:
        src=Path(d)/'input'; out=Path(d)/'video.mp4'; thumb=Path(d)/'thumb.jpg'; total=0
        with src.open('wb') as f:
            while chunk:=file.file.read(1024*1024):
                total+=len(chunk)
                if total>50*1024*1024: raise HTTPException(413,'Maximum upload 50 MB')
                f.write(chunk)
        try:
            subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(src),'-t','60','-vf','scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2','-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart',str(out)],check=True,timeout=90,capture_output=True)
            subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(out),'-frames:v','1',str(thumb)],check=True,timeout=20,capture_output=True)
        except (subprocess.SubprocessError,FileNotFoundError): raise HTTPException(422,'Video processing failed; choose a valid video')
        for path,name,mime in [(out,id+'.mp4','video/mp4'),(thumb,id+'.jpg','image/jpeg')]:
            if CLOUD:
                with path.open('rb') as f: bucket.upload_blob(name,f,content_settings=ContentSettings(content_type=mime))
            else: shutil.copyfile(path,MEDIA/name)
    item={'kind':'video','id':id,'title':title,'description':description,'author':user,'created':stamp(),'video':'/media/'+id+'.mp4','thumbnail':'/media/'+id+'.jpg'}; put(item); return item
@app.get('/media/{name}')
def media(name:str):
    import re
    if not re.fullmatch(r'[0-9a-f]{32}\.(mp4|jpg)',name): raise HTTPException(404)
    if CLOUD:
        sas=generate_blob_sas(account_name=blobs.account_name,container_name=bucket.container_name,blob_name=name,account_key=blobs.credential.account_key,permission=BlobSasPermissions(read=True),expiry=datetime.now(timezone.utc)+timedelta(minutes=30)); return RedirectResponse(bucket.get_blob_client(name).url+'?'+sas)
    p=MEDIA/name
    if not p.is_file(): raise HTTPException(404)
    return FileResponse(p)
@app.post('/api/videos/{id}/like',status_code=201)
def like(id:str,user:str=Depends(auth)):
    if not get('video',id): raise HTTPException(404)
    put({'kind':'like:'+id,'id':user,'created':stamp()}); return {'liked':True}
@app.get('/api/videos/{id}/comments')
def comments(id:str): return records('comment:'+id,0,50)
@app.post('/api/videos/{id}/comments',status_code=201)
def comment(id:str,c:Comment,user:str=Depends(auth)):
    if not get('video',id): raise HTTPException(404)
    item={'kind':'comment:'+id,'id':uuid.uuid4().hex,'author':user,'text':c.text,'created':stamp()}; put(item); return item
app.mount('/',StaticFiles(directory=ROOT/'static',html=True),name='static')
