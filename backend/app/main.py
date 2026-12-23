from datetime import date, datetime
from pathlib import Path
import json, uuid, base64, time, asyncio
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import or_
from pypdf import PdfReader
from docx import Document as DocxDocument
import httpx
from .config import settings
from .database import Base, engine, get_db, SessionLocal
from .models import User, Project, ProjectMember, BOQItem, Milestone, Expense, Material, MaterialTransaction, Inspection, Decision, ProjectDocument, ChatMessage, AuditLog, ProjectPhoto
from .security import hash_password, verify_password, create_token, current_user
from .agent import ask_ollama, build_messages, project_snapshot
from .calculations import boq_check, schedule_risks, expense_totals, budget_summary, material_available
from .docintel import classify_document, find_invoice_section, deterministic_invoice_extract, validate_invoice_fields, parse_llm_json

app=FastAPI(title="BuildPAT API",version="1.0.0",description="Owner-first construction intelligence. Local Ollama inference; no hosted AI fallback.")
origins=[x.strip() for x in settings.cors_origins.split(',') if x.strip()]
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=True,allow_methods=["*"],allow_headers=["*"])
Base.metadata.create_all(bind=engine)

def _ensure_schema(db: Session):
    """Additive migrations for existing SQLite databases. Never drops data."""
    if not settings.database_url.startswith("sqlite"):
        return
    from sqlalchemy import text, inspect
    insp = inspect(engine)
    # expenses.paid_amount_inr (part-paid support)
    cols = {c["name"] for c in insp.get_columns("expenses")}
    if "paid_amount_inr" not in cols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE expenses ADD COLUMN paid_amount_inr FLOAT"))
    # Backfill material transaction ledger for materials that have none.
    owner_cache = {}
    def _owner(pid):
        if pid not in owner_cache:
            pr = db.get(Project, pid)
            owner_cache[pid] = pr.owner_id if pr else 0
        return owner_cache[pid]
    mats = db.query(Material).all()
    for m in mats:
        has = db.query(MaterialTransaction).filter_by(material_id=m.id).first()
        if has:
            continue
        uid = _owner(m.project_id)
        if m.opening_qty:
            db.add(MaterialTransaction(project_id=m.project_id, material_id=m.id, txn_type="opening_stock", quantity=m.opening_qty, unit=m.unit, source=m.supplier or "Opening stock", user_id=uid, notes="Backfilled from opening stock"))
        if m.received_qty:
            db.add(MaterialTransaction(project_id=m.project_id, material_id=m.id, txn_type="received", quantity=m.received_qty, unit=m.unit, source=m.supplier or "", user_id=uid, notes="Backfilled from received quantity"))
        if m.used_qty:
            db.add(MaterialTransaction(project_id=m.project_id, material_id=m.id, txn_type="consumed", quantity=-abs(m.used_qty), unit=m.unit, source="", user_id=uid, notes="Backfilled from used quantity"))
    db.commit()

with SessionLocal() as _db:
    _ensure_schema(_db)

class AuthIn(BaseModel): phone:str=Field(min_length=8,max_length=24); password:str=Field(min_length=8,max_length=128)
class ProjectIn(BaseModel): name:str=Field(min_length=2,max_length=160); building_type:str="house"; location:str=""; built_up_area_sqft:float|None=None; floors:int|None=None; budget_inr:float|None=None; target_completion:date|None=None; description:str=""
class BOQIn(BaseModel): description:str; unit:str; quantity:float=Field(ge=0); rate_inr:float=Field(ge=0); quoted_amount_inr:float|None=Field(default=None,ge=0); source_note:str="Owner entered"
class MilestoneIn(BaseModel): title:str; planned_start:date|None=None; planned_end:date|None=None; actual_start:date|None=None; actual_end:date|None=None; progress_percent:float=Field(default=0,ge=0,le=100); status:str="not_started"; predecessor_ids:list[int]=[]; update_source:str="owner_entered"
class ExpenseIn(BaseModel): category:str; description:str; amount_inr:float=Field(gt=0); paid_to:str=""; payment_status:str="paid"; paid_amount_inr:float|None=Field(default=None,ge=0); expense_date:date|None=None; source_note:str="Owner entered"
class MaterialTxnIn(BaseModel): txn_type:str=Field(pattern="^(opening_stock|received|consumed|adjustment|returned)$"); quantity:float=Field(gt=0); txn_date:date|None=None; source:str=""; notes:str=""
class MaterialIn(BaseModel): name:str; unit:str; opening_qty:float=Field(default=0,ge=0); received_qty:float=Field(default=0,ge=0); used_qty:float=Field(default=0,ge=0); reorder_level:float=Field(default=0,ge=0); unit_cost_inr:float|None=None; supplier:str=""
class InspectionIn(BaseModel): title:str; stage:str="General"; observation:str; severity:str="observation"; status:str="open"; evidence_note:str=""
class DecisionIn(BaseModel): title:str; options:str=""; chosen_option:str=""; cost_impact_inr:float|None=None; time_impact_days:int|None=None; status:str="open"; notes:str=""
class ChatIn(BaseModel): message:str=Field(min_length=1,max_length=8000)
class MemberIn(BaseModel): phone:str; role:str=Field(pattern="^(engineer|contractor|viewer)$")

@app.get("/health")
def health(): return {"status":"ok","app":"BuildPAT","ai_provider":"self-hosted Ollama","model":settings.ollama_model,"database":"sqlite" if settings.database_url.startswith('sqlite') else "postgresql"}
@app.get("/")
def root(): return {"name":"BuildPAT API","docs":"/docs","health":"/health"}

@app.post("/auth/register")
def register(data:AuthIn,db:Session=Depends(get_db)):
    phone=''.join(ch for ch in data.phone if ch.isdigit() or ch=='+')
    if db.query(User).filter_by(phone=phone).first(): raise HTTPException(409,"An account with this phone number already exists. Sign in instead.")
    u=User(phone=phone,password_hash=hash_password(data.password),role='owner'); db.add(u); db.commit(); db.refresh(u)
    return {"access_token":create_token(u.id),"token_type":"bearer","user":{"id":u.id,"phone":u.phone,"role":u.role}}

@app.post("/auth/login")
def login(data:AuthIn,db:Session=Depends(get_db)):
    phone=''.join(ch for ch in data.phone if ch.isdigit() or ch=='+'); u=db.query(User).filter_by(phone=phone).first()
    if not u or not verify_password(data.password,u.password_hash): raise HTTPException(401,"Phone number or password is incorrect.")
    return {"access_token":create_token(u.id),"token_type":"bearer","user":{"id":u.id,"phone":u.phone,"role":u.role}}
@app.get('/me')
def me(user:User=Depends(current_user)): return {"id":user.id,"phone":user.phone,"role":user.role}

def project_role(project_id:int,user:User,db:Session,write=False):
    p=db.get(Project,project_id)
    if not p: raise HTTPException(404,"Project not found")
    if p.owner_id==user.id: return p,'owner'
    member=db.query(ProjectMember).filter_by(project_id=project_id,user_id=user.id).first()
    if not member: raise HTTPException(404,"Project not found")
    if write and member.role=='viewer': raise HTTPException(403,"Your project role is read-only")
    return p,member.role

def log(db,project_id,user_id,action,details=''):
    db.add(AuditLog(project_id=project_id,user_id=user_id,action=action,details=details)); db.commit()

def asdict_project(p): return {"id":p.id,"name":p.name,"building_type":p.building_type,"location":p.location,"built_up_area_sqft":p.built_up_area_sqft,"floors":p.floors,"budget_inr":p.budget_inr,"target_completion":p.target_completion,"description":p.description,"owner_id":p.owner_id,"created_at":p.created_at}
def asdict_boq(x): return {"id":x.id,"description":x.description,"unit":x.unit,"quantity":x.quantity,"rate_inr":x.rate_inr,"quoted_amount_inr":x.quoted_amount_inr,"source_note":x.source_note}
def asdict_milestone(m): return {"id":m.id,"title":m.title,"planned_start":m.planned_start,"planned_end":m.planned_end,"actual_start":m.actual_start,"actual_end":m.actual_end,"progress_percent":m.progress_percent,"status":m.status,"predecessor_ids":json.loads(m.predecessor_ids or '[]'),"update_source":m.update_source}

@app.post('/projects')
def create_project(data:ProjectIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p=Project(owner_id=user.id,**data.model_dump()); db.add(p); db.commit(); db.refresh(p); return asdict_project(p)
@app.get('/projects')
def list_projects(db:Session=Depends(get_db),user:User=Depends(current_user)):
    owned=db.query(Project).filter_by(owner_id=user.id).all(); memberships=db.query(ProjectMember).filter_by(user_id=user.id).all(); ids=[m.project_id for m in memberships]
    shared=db.query(Project).filter(Project.id.in_(ids)).all() if ids else []
    result=[]
    for p in owned+shared:
        role='owner' if p.owner_id==user.id else next((m.role for m in memberships if m.project_id==p.id),'viewer')
        result.append({**asdict_project(p),"my_role":role})
    return result
@app.get('/projects/{project_id}')
def get_project(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db); return {**asdict_project(p),"my_role":role}
@app.patch('/projects/{project_id}')
def update_project(project_id:int,data:ProjectIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True)
    if role!='owner': raise HTTPException(403,"Only the owner can edit project settings")
    for k,v in data.model_dump().items(): setattr(p,k,v)
    db.commit(); db.refresh(p); log(db,p.id,user.id,'project_updated'); return asdict_project(p)

@app.post('/projects/{project_id}/members')
def add_member(project_id:int,data:MemberIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True)
    if role!='owner': raise HTTPException(403,"Only the owner can invite project members")
    target=db.query(User).filter_by(phone=''.join(ch for ch in data.phone if ch.isdigit() or ch=='+')).first()
    if not target: raise HTTPException(404,"That phone number does not have a BuildPAT account yet. Ask them to register, then invite them again.")
    if target.id==p.owner_id: raise HTTPException(400,"The owner is already a project member")
    existing=db.query(ProjectMember).filter_by(project_id=p.id,user_id=target.id).first()
    if existing: existing.role=data.role
    else: db.add(ProjectMember(project_id=p.id,user_id=target.id,role=data.role))
    db.commit(); log(db,p.id,user.id,'member_invited',f'{target.phone}:{data.role}')
    return {"message":"Project access granted","phone":target.phone,"role":data.role}
@app.get('/projects/{project_id}/members')
def list_members(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db); members=db.query(ProjectMember).filter_by(project_id=p.id).all()
    return [{"phone":db.get(User,m.user_id).phone,"role":m.role} for m in members]

@app.post('/projects/{project_id}/boq')
def add_boq(project_id:int,data:BOQIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); x=BOQItem(project_id=p.id,**data.model_dump()); db.add(x); db.commit(); db.refresh(x); log(db,p.id,user.id,'boq_item_added',data.description); return asdict_boq(x)
@app.get('/projects/{project_id}/boq')
def list_boq(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); return [asdict_boq(x) for x in db.query(BOQItem).filter_by(project_id=p.id).all()]
@app.delete('/projects/{project_id}/boq/{item_id}')
def delete_boq(project_id:int,item_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); x=db.query(BOQItem).filter_by(id=item_id,project_id=p.id).first()
    if not x: raise HTTPException(404,'BOQ item not found')
    db.delete(x); db.commit(); log(db,p.id,user.id,'boq_item_deleted',str(item_id)); return {"deleted":True}
@app.get('/projects/{project_id}/boq/check')
def get_boq_check(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    project_role(project_id,user,db); return boq_check(db,project_id)

@app.post('/projects/{project_id}/milestones')
def add_milestone(project_id:int,data:MilestoneIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); d=data.model_dump(); d['predecessor_ids']=json.dumps(d['predecessor_ids']); m=Milestone(project_id=p.id,**d); db.add(m); db.commit(); db.refresh(m); log(db,p.id,user.id,'milestone_added',m.title); return asdict_milestone(m)
@app.get('/projects/{project_id}/milestones')
def list_milestones(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); return [asdict_milestone(m) for m in db.query(Milestone).filter_by(project_id=p.id).all()]
@app.patch('/projects/{project_id}/milestones/{mid}')
def update_milestone(project_id:int,mid:int,data:MilestoneIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); m=db.query(Milestone).filter_by(id=mid,project_id=p.id).first()
    if not m: raise HTTPException(404,'Milestone not found')
    d=data.model_dump(); d['predecessor_ids']=json.dumps(d['predecessor_ids'])
    for k,v in d.items(): setattr(m,k,v)
    db.commit(); log(db,p.id,user.id,'milestone_updated',m.title); return asdict_milestone(m)
@app.patch('/projects/{project_id}/milestones/{mid}/progress')
def update_milestone_progress(project_id:int,mid:int,progress_percent:float=Query(ge=0,le=100),status:str=Query(default='in_progress'),db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); m=db.query(Milestone).filter_by(id=mid,project_id=p.id).first()
    if not m: raise HTTPException(404,'Milestone not found')
    m.progress_percent=progress_percent
    if progress_percent>=100:
        m.actual_end=date.today(); m.status='completed'
    else:
        m.actual_end=None; m.status=status
    db.commit(); log(db,p.id,user.id,'milestone_progress_updated',f'{m.title}:{progress_percent}%'); return asdict_milestone(m)

@app.get('/projects/{project_id}/schedule-risk')
def get_schedule_risk(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    project_role(project_id,user,db); return schedule_risks(db,project_id)

@app.post('/projects/{project_id}/expenses')
def add_expense(project_id:int,data:ExpenseIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True)
    if role=='contractor': raise HTTPException(403,'Contractors cannot access owner financial records')
    if data.payment_status=='part_paid' and data.paid_amount_inr is not None and data.paid_amount_inr>data.amount_inr:
        raise HTTPException(400,'Paid amount cannot exceed the expense total')
    x=Expense(project_id=p.id,**data.model_dump()); db.add(x); db.commit(); db.refresh(x); log(db,p.id,user.id,'expense_added',f'{x.category}:{x.amount_inr}'); return {"id":x.id,"category":x.category,"description":x.description,"amount_inr":x.amount_inr,"paid_amount_inr":x.paid_amount_inr,"payment_status":x.payment_status,"expense_date":x.expense_date}
@app.get('/projects/{project_id}/expenses')
def list_expenses(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db)
    if role=='contractor': raise HTTPException(403,'Contractors cannot access owner financial records')
    rows=db.query(Expense).filter_by(project_id=p.id).order_by(Expense.expense_date.desc()).all()
    return [{"id":x.id,"category":x.category,"description":x.description,"amount_inr":x.amount_inr,"paid_amount_inr":x.paid_amount_inr,"paid_to":x.paid_to,"payment_status":x.payment_status,"expense_date":x.expense_date,"source_note":x.source_note} for x in rows]

@app.post('/projects/{project_id}/materials')
def add_material(project_id:int,data:MaterialIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); x=Material(project_id=p.id,**data.model_dump()); db.add(x); db.flush()
    # Write matching ledger entries so stock history stays consistent.
    if x.opening_qty: db.add(MaterialTransaction(project_id=p.id,material_id=x.id,txn_type='opening_stock',quantity=x.opening_qty,unit=x.unit,source=x.supplier or 'Opening stock',user_id=user.id,notes='Initial opening stock'))
    if x.received_qty: db.add(MaterialTransaction(project_id=p.id,material_id=x.id,txn_type='received',quantity=x.received_qty,unit=x.unit,source=x.supplier or '',user_id=user.id,notes='Recorded receipt'))
    if x.used_qty: db.add(MaterialTransaction(project_id=p.id,material_id=x.id,txn_type='consumed',quantity=-abs(x.used_qty),unit=x.unit,source='',user_id=user.id,notes='Recorded usage'))
    db.commit(); db.refresh(x); log(db,p.id,user.id,'material_recorded',x.name); return {"id":x.id,**data.model_dump(),"available_qty":material_available(db,x.id)}
@app.get('/projects/{project_id}/materials')
def list_materials(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); rows=db.query(Material).filter_by(project_id=p.id).all()
    out=[]
    for x in rows:
        avail=material_available(db,x.id)
        out.append({"id":x.id,"name":x.name,"unit":x.unit,"opening_qty":x.opening_qty,"received_qty":x.received_qty,"used_qty":x.used_qty,"available_qty":avail,"reorder_level":x.reorder_level,"unit_cost_inr":x.unit_cost_inr,"supplier":x.supplier,"low_stock":avail<=x.reorder_level})
    return out

def _txn_dict(t): return {"id":t.id,"material_id":t.material_id,"txn_type":t.txn_type,"quantity":t.quantity,"unit":t.unit,"txn_date":t.txn_date,"source":t.source,"notes":t.notes,"created_at":t.created_at}

@app.post('/projects/{project_id}/materials/{material_id}/transactions')
def add_material_txn(project_id:int,material_id:int,data:MaterialTxnIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True)
    m=db.query(Material).filter_by(id=material_id,project_id=p.id).first()
    if not m: raise HTTPException(404,'Material not found')
    sign={'opening_stock':1,'received':1,'consumed':-1,'returned':-1,'adjustment':1}[data.txn_type]
    qty=data.quantity if data.txn_type=='adjustment' else data.quantity*sign
    t=MaterialTransaction(project_id=p.id,material_id=m.id,txn_type=data.txn_type,quantity=qty,unit=m.unit,txn_date=data.txn_date or date.today(),source=data.source,user_id=user.id,notes=data.notes)
    db.add(t); db.commit(); db.refresh(t); log(db,p.id,user.id,'material_txn',f'{m.name}:{data.txn_type}:{qty}')
    return {**_txn_dict(t),"available_qty":material_available(db,m.id)}

@app.get('/projects/{project_id}/materials/{material_id}/transactions')
def list_material_txns(project_id:int,material_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db)
    m=db.query(Material).filter_by(id=material_id,project_id=p.id).first()
    if not m: raise HTTPException(404,'Material not found')
    rows=db.query(MaterialTransaction).filter_by(material_id=m.id).order_by(MaterialTransaction.txn_date.desc(),MaterialTransaction.id.desc()).all()
    return {"material":{"id":m.id,"name":m.name,"unit":m.unit},"available_qty":material_available(db,m.id),"transactions":[_txn_dict(t) for t in rows]}

@app.get('/projects/{project_id}/material-transactions')
def list_all_material_txns(project_id:int,material_id:int|None=Query(default=None),db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db)
    q=db.query(MaterialTransaction).filter_by(project_id=p.id)
    if material_id is not None: q=q.filter_by(material_id=material_id)
    rows=q.order_by(MaterialTransaction.txn_date.desc(),MaterialTransaction.id.desc()).limit(300).all()
    names={m.id:m.name for m in db.query(Material).filter_by(project_id=p.id).all()}
    return [{**_txn_dict(t),"material_name":names.get(t.material_id,"?")} for t in rows]

@app.post('/projects/{project_id}/inspections')
def add_inspection(project_id:int,data:InspectionIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); x=Inspection(project_id=p.id,recorded_by=user.id,**data.model_dump()); db.add(x); db.commit(); db.refresh(x); log(db,p.id,user.id,'inspection_recorded',x.title); return {"id":x.id,**data.model_dump()}
@app.get('/projects/{project_id}/inspections')
def list_inspections(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); rows=db.query(Inspection).filter_by(project_id=p.id).order_by(Inspection.created_at.desc()).all()
    return [{"id":x.id,"title":x.title,"stage":x.stage,"observation":x.observation,"severity":x.severity,"status":x.status,"evidence_note":x.evidence_note,"created_at":x.created_at} for x in rows]

@app.post('/projects/{project_id}/decisions')
def add_decision(project_id:int,data:DecisionIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); x=Decision(project_id=p.id,**data.model_dump()); db.add(x); db.commit(); db.refresh(x); log(db,p.id,user.id,'decision_recorded',x.title); return {"id":x.id,**data.model_dump()}
@app.get('/projects/{project_id}/decisions')
def list_decisions(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); rows=db.query(Decision).filter_by(project_id=p.id).order_by(Decision.created_at.desc()).all()
    return [{"id":x.id,"title":x.title,"options":x.options,"chosen_option":x.chosen_option,"cost_impact_inr":x.cost_impact_inr,"time_impact_days":x.time_impact_days,"status":x.status,"notes":x.notes,"created_at":x.created_at} for x in rows]

@app.post('/projects/{project_id}/documents')
async def upload_document(project_id:int,file:UploadFile=File(...),db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); suffix=Path(file.filename or 'upload').suffix.lower(); allowed={'.pdf','.txt','.md','.docx'}
    if suffix not in allowed: raise HTTPException(400,'Supported document formats: PDF, DOCX, TXT and MD. Image files can be attached to inspection records as evidence notes; automated image interpretation is not enabled in this build.')
    content=await file.read()
    if len(content)>settings.max_upload_mb*1024*1024: raise HTTPException(413,f'File exceeds {settings.max_upload_mb} MB upload limit')
    safe=f'{uuid.uuid4().hex}{suffix}'; path=Path(settings.upload_dir)/safe; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(content); extracted=''
    try:
        if suffix=='.pdf': extracted='\n'.join(page.extract_text() or '' for page in PdfReader(str(path)).pages)
        elif suffix=='.docx': extracted='\n'.join(x.text for x in DocxDocument(str(path)).paragraphs)
        else: extracted=content.decode('utf-8',errors='replace')
    except Exception: extracted='[Text extraction failed. Original file retained for manual review.]'
    d=ProjectDocument(project_id=p.id,uploaded_by=user.id,filename=file.filename or safe,stored_path=str(path),content_type=file.content_type or '',extracted_text=extracted[:500000]); db.add(d); db.commit(); db.refresh(d); log(db,p.id,user.id,'document_uploaded',d.filename)
    return {"id":d.id,"filename":d.filename,"extracted_characters":len(d.extracted_text),"text_searchable":bool(d.extracted_text.strip()),"note":"Text extraction is not document authentication or technical verification. Scanned PDFs require OCR, which is not included."}
@app.get('/projects/{project_id}/documents/{document_id}/classify')
def classify_project_document(project_id:int,document_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); d=db.query(ProjectDocument).filter_by(id=document_id,project_id=p.id).first()
    if not d: raise HTTPException(404,'Document not found')
    if not d.extracted_text.strip(): return {"filename":d.filename,"document_type":"unknown","warnings":["No extractable text; classification not possible."]}
    return {"filename":d.filename,**classify_document(d.extracted_text,d.filename)}

@app.post('/projects/{project_id}/documents/{document_id}/extract-invoice')
async def extract_invoice(project_id:int,document_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); d=db.query(ProjectDocument).filter_by(id=document_id,project_id=p.id).first()
    if not d: raise HTTPException(404,'Document not found')
    if not d.extracted_text.strip(): raise HTTPException(400,'No extractable text found. Scanned invoices need OCR first.')
    classification=classify_document(d.extracted_text,d.filename)
    section=find_invoice_section(d.extracted_text)
    warnings=list(classification.get('warnings',[]))
    if not section['found']:
        return {'filename':d.filename,'document_type':classification['document_type'],'invoice_section_found':False,
                'reason':section['reason'],'candidate_extraction':None,'warnings':warnings+['No invoice section could be isolated; extraction was not attempted rather than guessing.'],
                'verification_note':'AI extraction is a draft. Compare every field with the original invoice before recording or paying.'}
    section_text=section['section_text']
    # 1) Deterministic extraction from the invoice section only.
    fields=deterministic_invoice_extract(section_text)
    extraction_method='deterministic'
    # 2) Optional LLM enrichment, restricted to the invoice section, then validated
    #    so no figure that is absent from the section can survive.
    llm_fields=None
    try:
        prompt=("Extract invoice fields from ONLY this invoice section of a document. "
                "Return valid JSON only with keys: supplier_name, invoice_number, invoice_date, gstin, place_of_supply, "
                "subtotal_inr, cgst_inr, sgst_inr, igst_inr, total_inr, due_date, "
                "line_items (array of objects with description, quantity, unit, rate_inr, amount_inr), uncertainties (array of strings). "
                "Use null for absent fields. Do not calculate missing tax, do not invent GSTIN/dates/totals, and do not use any figure that is not printed in the text.\n\n"
                f"Document filename: {d.filename}\nInvoice section:\n{section_text[:16000]}")
        raw=await ask_ollama([{'role':'system','content':'You extract visible invoice text carefully. Output JSON only. Do not claim authenticity or GST compliance. Use null for missing fields.'},{'role':'user','content':prompt}])
        parsed=parse_llm_json(raw)
        if isinstance(parsed,dict):
            llm_fields=parsed
    except Exception:
        llm_fields=None
    if llm_fields:
        # Merge: keep deterministic scalar values; fill gaps from LLM; then validate all money figures verbatim.
        merged=dict(fields)
        for k in ['supplier_name','invoice_number','invoice_date','gstin','place_of_supply','subtotal_inr','cgst_inr','sgst_inr','igst_inr','total_inr','due_date']:
            if merged.get(k) is None and llm_fields.get(k) is not None:
                merged[k]=llm_fields.get(k)
        if not merged.get('line_items') and llm_fields.get('line_items'):
            merged['line_items']=llm_fields['line_items']
        validated=validate_invoice_fields(merged,section_text)
        fields=validated['fields']
        warnings+=validated['warnings']
        extraction_method='deterministic+llm_validated'
        if llm_fields.get('uncertainties'):
            warnings+=[str(u) for u in llm_fields['uncertainties'][:5]]
    else:
        fields=validate_invoice_fields(fields,section_text)['fields']
    if classification['document_type']=='mixed_document':
        warnings.append('This PDF contains multiple document sections; only the invoice section was used for invoice fields. BOQ/quotation content was kept separate.')
    if fields.get('total_inr') is None:
        warnings.append('No invoice total could be determined from the invoice section; do not assume one.')
    return {'filename':d.filename,'document_type':classification['document_type'],'invoice_section_found':True,
            'invoice_section_lines':section.get('line_range'),'extraction_method':extraction_method,
            'candidate_extraction':fields,'warnings':warnings,
            'verification_note':'AI extraction is a draft. Compare every field with the original invoice before recording or paying.'}

@app.get('/projects/{project_id}/documents')
def list_documents(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); return [{"id":d.id,"filename":d.filename,"extracted_characters":len(d.extracted_text or ''),"created_at":d.created_at} for d in db.query(ProjectDocument).filter_by(project_id=p.id).all()]

@app.post('/projects/{project_id}/site-photos')
async def upload_site_photo(project_id:int,file:UploadFile=File(...),stage:str=Query(default='General'),db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True)
    suffix=Path(file.filename or 'photo').suffix.lower()
    if suffix not in {'.jpg','.jpeg','.png','.webp'}: raise HTTPException(400,'Supported photo formats: JPG, JPEG, PNG and WEBP')
    content=await file.read()
    if len(content)>settings.max_upload_mb*1024*1024: raise HTTPException(413,'Photo exceeds upload limit')
    safe=f'{uuid.uuid4().hex}{suffix}'; path=Path(settings.upload_dir)/safe; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(content)
    analysis='Photo stored. Automated visual analysis is not configured; add OLLAMA_VISION_MODEL and download a compatible vision model to enable it.'; model=''
    if settings.ollama_vision_model:
        prompt='Review this construction site photo for visible observations only. Do not certify structural safety or infer hidden reinforcement, concrete strength, dimensions or compliance. List visible conditions, uncertainties, and specific questions/evidence the owner should request from the responsible site engineer. If image details are unclear, say so.'
        payload={'model':settings.ollama_vision_model,'messages':[{'role':'user','content':prompt,'images':[base64.b64encode(content).decode('ascii')]}],'stream':False,'think':False,'options':{'temperature':0.2,'num_predict':500}}
        try:
            async with httpx.AsyncClient(timeout=180) as client:
                r=await client.post(settings.ollama_base_url.rstrip('/')+'/api/chat',json=payload); r.raise_for_status(); analysis=r.json().get('message',{}).get('content','') or analysis; model=settings.ollama_vision_model
        except Exception as exc: analysis=f'Photo stored, but visual analysis failed ({type(exc).__name__}). The image has not been assessed.'; model=settings.ollama_vision_model
    row=ProjectPhoto(project_id=p.id,uploaded_by=user.id,filename=file.filename or safe,stored_path=str(path),stage=stage,analysis=analysis,analysis_model=model); db.add(row); db.commit(); db.refresh(row); log(db,p.id,user.id,'site_photo_uploaded',row.filename)
    return {'id':row.id,'filename':row.filename,'stage':row.stage,'analysis':row.analysis,'analysis_model':row.analysis_model,'visual_analysis_enabled':bool(model)}
@app.get('/projects/{project_id}/site-photos')
def list_site_photos(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); rows=db.query(ProjectPhoto).filter_by(project_id=p.id).order_by(ProjectPhoto.created_at.desc()).all()
    return [{'id':x.id,'filename':x.filename,'stage':x.stage,'analysis':x.analysis,'analysis_model':x.analysis_model,'created_at':x.created_at} for x in rows]

@app.post('/projects/{project_id}/documents/compare')
async def compare_documents(project_id:int,document_a_id:int=Query(...),document_b_id:int=Query(...),db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); a=db.query(ProjectDocument).filter_by(id=document_a_id,project_id=p.id).first(); b=db.query(ProjectDocument).filter_by(id=document_b_id,project_id=p.id).first()
    if not a or not b: raise HTTPException(404,'Both documents must belong to this project')
    if not a.extracted_text.strip() or not b.extracted_text.strip(): raise HTTPException(400,'Both documents need extractable text. Scanned PDFs need OCR first.')
    prompt=f"Compare these two project documents for the owner. Identify only supported differences in quantities, rates, scope, dates, specifications, exclusions and inconsistencies. Quote short evidence snippets and label uncertainties. Do not decide which document is authoritative. Document A ({a.filename}):\n{a.extracted_text[:14000]}\n\nDocument B ({b.filename}):\n{b.extracted_text[:14000]}"
    answer=await ask_ollama([{'role':'system','content':'You are BuildPAT document comparison assistant. Be evidence-led and concise. Do not invent differences or treat documents as verified.'},{'role':'user','content':prompt}])
    return {'document_a':a.filename,'document_b':b.filename,'comparison':answer,'model':settings.ollama_model}

@app.get('/projects/{project_id}/dashboard')
def dashboard(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db); s=project_snapshot(db,p)
    return {"project":asdict_project(p),"role":role,"snapshot":s,"financial_summary":budget_summary(db,p),"boq_check":boq_check(db,p.id),"schedule_risks":schedule_risks(db,p.id)}

@app.post('/projects/{project_id}/chat')
async def chat(project_id:int,data:ChatIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db); msg=ChatMessage(project_id=p.id,user_id=user.id,role='user',content=data.message); db.add(msg); db.commit()
    messages=build_messages(db,p,user.id,data.message); answer=await ask_ollama(messages)
    db.add(ChatMessage(project_id=p.id,user_id=user.id,role='assistant',content=answer)); db.commit()
    return {"answer":answer,"model":settings.ollama_model,"provider":"self-hosted Ollama","external_fallback":False}

# Developer diagnostics: last chat request timings per project (not shown in the owner UI).
LAST_CHAT_DIAG: dict[int, dict] = {}

@app.post('/projects/{project_id}/chat/stream')
async def chat_stream(project_id:int,data:ChatIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    t_start=time.perf_counter()
    p,role=project_role(project_id,user,db)
    db.add(ChatMessage(project_id=p.id,user_id=user.id,role='user',content=data.message)); db.commit()
    t_db_write=time.perf_counter()
    prep: dict = {}
    messages=build_messages(db,p,user.id,data.message,timings=prep)
    t_context=time.perf_counter()
    diag={"project_id":project_id,"question_chars":len(data.message),
          "request_to_db_write_ms":round((t_db_write-t_start)*1000,1),
          "context_build_ms":round((t_context-t_db_write)*1000,1),
          **prep}
    async def events():
        answer=[]; first_token_at=None; last_token_at=None; done_reason=None; truncated=False; continuations=0
        url=settings.ollama_base_url.rstrip('/')+'/api/chat'
        base_options={"temperature":0.25,"num_ctx":settings.ollama_num_ctx,"num_predict":settings.ollama_num_predict}
        conv_messages=list(messages)
        t_ollama_sent=time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180,connect=4)) as client:
                while True:
                    payload={"model":settings.ollama_model,"messages":conv_messages,"stream":True,"think":False,"keep_alive":settings.ollama_keep_alive,"options":base_options}
                    async with client.stream('POST',url,json=payload) as r:
                        r.raise_for_status()
                        async for line in r.aiter_lines():
                            if not line: continue
                            item=json.loads(line); chunk=item.get('message',{}).get('content','')
                            if chunk:
                                now=time.perf_counter()
                                if first_token_at is None: first_token_at=now
                                last_token_at=now
                                answer.append(chunk); yield 'data: '+json.dumps({"token":chunk},ensure_ascii=False)+'\n\n'
                            if item.get('done'):
                                done_reason=item.get('done_reason'); break
                    if done_reason!='length' or continuations>=2:
                        break
                    continuations+=1
                    partial=''.join(answer).strip()
                    conv_messages=list(messages)+[{"role":"assistant","content":partial},{"role":"user","content":"Continue exactly where you stopped. Do not repeat any earlier text."}]
                    yield 'data: '+json.dumps({"token":"\n\n"},ensure_ascii=False)+'\n\n'
            full=''.join(answer).strip() or 'The local model returned an empty answer.'
            truncated = done_reason=='length'
            if truncated:
                full += "\n\n*(Answer reached the maximum response length — ask me to continue for the rest.)*"
                yield 'data: '+json.dumps({"token":"\n\n*(Answer reached the maximum response length — ask me to continue for the rest.)*"},ensure_ascii=False)+'\n\n'
        except Exception as e:
            full=f"BuildPAT could not complete the local AI request ({type(e).__name__}). Check that Ollama is running and the configured model is available."
            yield 'data: '+json.dumps({"token":full},ensure_ascii=False)+'\n\n'
        t_end=time.perf_counter()
        db.add(ChatMessage(project_id=p.id,user_id=user.id,role='assistant',content=full)); db.commit()
        diag.update({
            "ollama_request_sent_ms":round((t_ollama_sent-t_context)*1000,1),
            "ollama_first_token_ms":round((first_token_at-t_ollama_sent)*1000,1) if first_token_at else None,
            "ollama_last_token_ms":round((last_token_at-t_ollama_sent)*1000,1) if last_token_at else None,
            "total_ms":round((t_end-t_start)*1000,1),
            "done_reason":done_reason,"truncated":truncated,"continuations":continuations,
            "answer_chars":len(full),
        })
        LAST_CHAT_DIAG[project_id]=diag
        print(f"[BuildPAT chat diag] project={project_id} " + " ".join(f"{k}={v}" for k,v in diag.items() if v is not None))
        yield 'data: '+json.dumps({"done":True,"model":settings.ollama_model,"diagnostics":diag},ensure_ascii=False)+'\n\n'
    return StreamingResponse(events(),media_type='text/event-stream',headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@app.get('/projects/{project_id}/chat/diagnostics')
def chat_diagnostics(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    project_role(project_id,user,db)
    return LAST_CHAT_DIAG.get(project_id) or {"detail":"No chat request recorded yet for this project."}
@app.get('/projects/{project_id}/chat/history')
def chat_history(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,_=project_role(project_id,user,db); rows=db.query(ChatMessage).filter_by(project_id=p.id,user_id=user.id).order_by(ChatMessage.created_at.asc()).limit(300).all()
    return [{"id":x.id,"role":x.role,"content":x.content,"created_at":x.created_at} for x in rows]
@app.delete('/projects/{project_id}/chat/history')
def clear_chat(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db,True); db.query(ChatMessage).filter_by(project_id=p.id,user_id=user.id).delete(); db.commit(); return {"cleared":True}
@app.get('/projects/{project_id}/audit')
def audit(project_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    p,role=project_role(project_id,user,db)
    if role!='owner': raise HTTPException(403,'Only the owner can view the full audit log')
    return [{"id":x.id,"action":x.action,"details":x.details,"user_phone":db.get(User,x.user_id).phone,"created_at":x.created_at} for x in db.query(AuditLog).filter_by(project_id=p.id).order_by(AuditLog.created_at.desc()).limit(200).all()]

@app.get('/ai/status')
async def ai_status():
    try:
        async with httpx.AsyncClient(timeout=4) as c:
            r=await c.get(settings.ollama_base_url.rstrip('/')+'/api/tags'); r.raise_for_status(); names=[m.get('name') for m in r.json().get('models',[])]
            return {"status":"connected","configured_model":settings.ollama_model,"model_available":settings.ollama_model in names,"models":names}
    except Exception: return {"status":"offline","configured_model":settings.ollama_model,"model_available":False,"models":[]}

async def _warm_ollama(attempts:int=3,delay:float=12.0):
    """Preload the configured model into Ollama so the first chat request does not pay model-load latency."""
    url=settings.ollama_base_url.rstrip('/')+'/api/generate'
    payload={"model":settings.ollama_model,"prompt":"ok","stream":False,"keep_alive":settings.ollama_keep_alive,"options":{"num_predict":1,"temperature":0}}
    for i in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120,connect=4)) as c:
                r=await c.post(url,json=payload); r.raise_for_status()
                print(f"[BuildPAT warmup] model '{settings.ollama_model}' preloaded into Ollama (attempt {i+1})")
                return
        except Exception as e:
            print(f"[BuildPAT warmup] attempt {i+1} failed ({type(e).__name__}); retrying in {delay}s")
            await asyncio.sleep(delay)

@app.on_event('startup')
async def _startup_warmup():
    asyncio.create_task(_warm_ollama())

@app.post('/ai/warmup')
async def ai_warmup(user:User=Depends(current_user)):
    await _warm_ollama(attempts=1)
    return {"status":"warmup_requested","model":settings.ollama_model}
