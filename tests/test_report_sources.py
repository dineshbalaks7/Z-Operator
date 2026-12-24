from fastapi.testclient import TestClient
from app.main import create_app
from app.db.models import TaskRecord, ExtractionResultRecord
from tests.conftest import FakeGroqClient


def test_report_sources_filter_by_owned_extraction_before_pagination(test_settings):
    app=create_app(settings=test_settings.model_copy(update={'scheduler_enabled':False}),llm_client=FakeGroqClient())
    with TestClient(app,headers={'X-API-Key':'key-a'}) as client:
        with app.state.db_manager.SessionLocal() as db:
            source=TaskRecord(user_id='user-a',instruction='Extract empty table',status='completed')
            nav=TaskRecord(user_id='user-a',instruction='Navigation only',status='completed')
            other=TaskRecord(user_id='user-b',instruction='Private extraction',status='completed')
            db.add_all([source,nav,other]);db.commit()
            for task in (source,other):
                db.add(ExtractionResultRecord(task_id=task.id,user_id=task.user_id,source_url='http://localhost',columns_json=['Name'],rows_json=[],count_verified=True))
            db.commit();source_id=source.id;nav_id=nav.id
        sources=client.get('/api/v1/tasks?status=completed&has_extraction=true&limit=1').json()
        assert [item['id'] for item in sources]==[source_id]
        assert [item['id'] for item in client.get('/api/v1/tasks?has_extraction=false').json()]==[nav_id]
        assert len(client.get('/api/v1/tasks?status=completed').json())==2
        assert len(client.get('/api/v1/tasks?has_extraction=true',headers={'X-API-Key':'key-b'}).json())==1
