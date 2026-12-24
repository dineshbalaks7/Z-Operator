from __future__ import annotations
import json, re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import Table, Column, String, Text, MetaData, select, delete
from app.db.session import create_db_engine

STATUSES = ['Pending', 'Open', 'Resolved']
PRIORITIES = ['Low', 'Medium', 'High']
CATEGORIES = ['Sales', 'Technical Support', 'Billing', 'Product Demo', 'Other']
SOURCES = ['Website', 'Phone', 'Email', 'WhatsApp', 'Referral', 'Walk-in']
STATES = ['Andaman and Nicobar Islands','Andhra Pradesh','Arunachal Pradesh','Assam','Bihar','Chandigarh','Chhattisgarh','Dadra and Nagar Haveli and Daman and Diu','Delhi','Goa','Gujarat','Haryana','Himachal Pradesh','Jammu and Kashmir','Jharkhand','Karnataka','Kerala','Ladakh','Lakshadweep','Madhya Pradesh','Maharashtra','Manipur','Meghalaya','Mizoram','Nagaland','Odisha','Puducherry','Punjab','Rajasthan','Sikkim','Tamil Nadu','Telangana','Tripura','Uttar Pradesh','Uttarakhand','West Bengal']
def now(): return datetime.now(ZoneInfo('Asia/Kolkata')).isoformat(timespec='seconds')
def validate(d, customer=False):
    errors = {}
    for key in (['customer','email'] if customer else ['customer','email','subject']):
        if not d.get(key,'').strip(): errors[key] = 'This field is required.'
    if d.get('email') and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',d['email']): errors['email']='Enter a valid email address.'
    if d.get('mobile') and not re.fullmatch(r'(?:\+91[ -]?)?[6-9][0-9]{9}',d['mobile']): errors['mobile']='Enter a ten-digit Indian mobile, optionally prefixed with +91.'
    if d.get('pin') and not re.fullmatch(r'[1-9][0-9]{5}',d['pin']): errors['pin']='Enter a six-digit PIN code.'
    if d.get('gstin') and not re.fullmatch(r'[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]',d['gstin']): errors['gstin']='Enter a valid 15-character GSTIN.'
    for key, choices in dict(status=STATUSES,priority=PRIORITIES,category=CATEGORIES,lead_source=SOURCES,customer_type=['Individual','Business'],state=STATES).items():
        if d.get(key) and d[key] not in choices: errors[key]='Choose a listed value.'
    for key in ['follow_up']:
        if d.get(key):
            try: datetime.strptime(d[key],'%Y-%m-%d')
            except ValueError: errors[key]='Enter a valid date.'
    if d.get('estimated_value'):
        from decimal import Decimal, InvalidOperation
        try:
            value=Decimal(d['estimated_value'])
            if not value.is_finite() or value<0: raise InvalidOperation
        except InvalidOperation: errors['estimated_value']='Enter a non-negative amount.'
    return errors

class CRMStore:
    def __init__(self,url):
        self.engine=create_db_engine(url)
        meta=MetaData()
        self.table=Table('crm_records',meta,Column('id',String,primary_key=True),Column('kind',String),Column('payload',Text))
        meta.create_all(self.engine)
        if not self.list('enquiry'): self.reset()
    def list(self,kind='enquiry'):
        with self.engine.connect() as c: return [json.loads(r.payload) for r in c.execute(select(self.table).where(self.table.c.kind==kind))]
    def get(self,id):
        with self.engine.connect() as c:
            row=c.execute(select(self.table).where(self.table.c.id==id)).first()
            return json.loads(row.payload) if row else None
    def save(self,d,kind='enquiry',id=None,token=''):
        with self.engine.begin() as c:
            if self.engine.dialect.name=='sqlite': c.exec_driver_sql('BEGIN IMMEDIATE')
            records=[json.loads(r.payload) for r in c.execute(select(self.table).where(self.table.c.kind==kind))]
            if token and not id:
                old=next((r for r in records if r.get('_token')==token),None)
                if old: return old
            old=next((r for r in records if r['id']==id),{})
            prefix=f'ENQ-{now()[:4]}-' if kind=='enquiry' else 'CUS-'
            number=max([int(r['id'].split('-')[-1]) for r in records if r['id'].startswith(prefix)]+[0])+1
            item={**old,**d,'id':id or f'{prefix}{number:04d}','created_at':old.get('created_at',now()),'updated_at':now(),'_token':token or old.get('_token','')}
            if id: c.execute(delete(self.table).where(self.table.c.id==id))
            c.execute(self.table.insert().values(id=item['id'],kind=kind,payload=json.dumps(item)))
            return item
    def reset(self):
        with self.engine.begin() as c: c.execute(delete(self.table))
        cities=['Chennai','Bengaluru','Hyderabad','Mumbai','Pune','Delhi','Ahmedabad','Kochi']
        names=['Dinesh Kumar','Priya Nair','Meera Iyer','Arjun Shah','Kavya Menon','Ananya Sharma','Ravi Patel','Sneha Rao']
        subjects=['GST invoice errors','Tally integration','Payment reconciliation','Inventory sync','Software installation','Product demo']
        for i in range(40):
            d=dict(customer=names[i%8],email=f'contact{i+1}@example.com',company=f'Fictional {cities[i%8]} Traders {i+1}',city=cities[i%8],state=['Tamil Nadu','Karnataka','Telangana','Maharashtra','Maharashtra','Delhi','Gujarat','Kerala'][i%8],pin='',mobile='',customer_type='Business',gstin='')
            customer=self.save(d,'customer')
            self.save({**d,'customer_id':customer['id'],'subject':subjects[i%6],'notes':'Fictional demonstration enquiry.','description':'Please help our accounts team.','status':STATUSES[i%3],'priority':PRIORITIES[i%3],'category':CATEGORIES[i%5],'lead_source':SOURCES[i%6],'assigned_employee':['Asha Rao','Vikram Singh','Neha Joshi'][i%3],'estimated_value':str(125000+i*500),'follow_up':(datetime.now(ZoneInfo('Asia/Kolkata')).date()+timedelta(days=i%5-2)).isoformat(),'escalated':'yes' if i%7==0 else '', 'escalation_reason':'Specialist assistance requested' if i%7==0 else ''})

def filtered(store,params):
    rows=store.list()
    for k in ['status','priority','city','assigned_employee','escalated']:
        v=params.get(k,'')
        if v and v!='All': rows=[r for r in rows if (r.get(k,'') or 'no').casefold()==v.casefold()]
    q=params.get('q','').casefold()
    if q: rows=[r for r in rows if q in ' '.join(str(v) for v in r.values()).casefold()]
    for k,op in [('date_from',lambda a,b:a>=b),('date_to',lambda a,b:a<=b)]:
        if params.get(k): rows=[r for r in rows if op(r['created_at'][:10],params[k])]
    return rows

if __name__=='__main__':
    import argparse
    from app.core.config import get_settings
    parser=argparse.ArgumentParser(); parser.add_argument('--reset',action='store_true',required=True); parser.parse_args()
    CRMStore(get_settings().database_url).reset()
    print('Reset CRM to 40 fictional enquiries.')
