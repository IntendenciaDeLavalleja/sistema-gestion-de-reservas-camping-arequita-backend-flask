from pathlib import Path

import pytest
import sqlalchemy as sa
from flask import Flask, current_app
from flask_migrate import Migrate

from app.extensions import db


MIGRATIONS = Path(__file__).resolve().parents[1] / 'migrations'
CLEAN = ['-x', 'reservas_anteriores=eliminar']
SITE = """
INSERT INTO camping_services
    (id,slug,service_type,name_es,name_en,name_pt,description_es,description_en,description_pt,
     price,currency,capacity,total_units,available_units,rating_avg,rating_count,is_active)
VALUES
    (1,'bosque','cabin','Bosque','Forest','Bosque','Vista','View','Vista',2500,'UYU',4,5,1,4,1,1),
    (2,'rio','camping','Rio','River','Rio','Camping','Camping','Camping',700,'UYU',3,9,0,0,0,0);
INSERT INTO admin_users (id,username,email,is_active) VALUES (1,'ana','ana@example.org',1);
INSERT INTO activity_logs (user_id,username,action,details) VALUES (1,'ana','alta','Registro anterior');
INSERT INTO service_images (service_id,url,sort_order) VALUES (1,'/bosque.webp',1);
INSERT INTO hero_images (url,sort_order,is_active) VALUES ('/inicio.webp',1,1);
INSERT INTO media_assets (object_name,url,mime_type,size_bytes,usage_type)
    VALUES ('inicio.webp','/inicio.webp','image/webp',1000,'hero');
INSERT INTO service_reviews (service_id,author_name,rating,comment_es,comment_en,comment_pt)
    VALUES (1,'Ejemplo',4,'Bien','Good','Bem');
INSERT INTO amenities (id,name_es,icon) VALUES (1,'Piscina','pool');
INSERT INTO service_amenities (service_id,amenity_id) VALUES (1,1);
INSERT INTO suggestions (name,email,category,message,lang,status)
    VALUES ('Eva','eva@example.org','general','Comentario','es','pendiente');
INSERT INTO localities (id,name) VALUES (1,'Centro');
INSERT INTO procedures (id,name,category) VALUES (1,'Tramite','general');
INSERT INTO appointment_slots (id,procedure_id,locality_id,date,time)
    VALUES (1,1,1,'2099-02-01','09:00:00');
INSERT INTO reservations (code,ci,first_name,last_name,email,procedure_id,locality_id,slot_id,date,time)
    VALUES ('TURNO','00000000','Eva','Prueba','eva@example.org',1,1,1,'2099-02-01','09:00:00');
"""


def upgrade(*args):
    result = current_app.test_cli_runner().invoke(args=['db', 'upgrade', *args])
    assert result.exit_code == 0, result.output or str(result.exception)


@pytest.fixture
def previous_site():
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    db.init_app(app)
    Migrate(app, db, directory=str(MIGRATIONS))
    with app.app_context():
        upgrade('b7f7d9c2e41a')
        with db.engine.begin() as connection:
            for statement in SITE.strip().split(';'):
                if statement.strip():
                    connection.exec_driver_sql(statement)
        yield


def book(*statuses):
    statement = sa.text("""
        INSERT INTO pre_reservations
            (service_id,code,confirmation_token,status,full_name,email,phone,guests,
             check_in,check_out,lang,created_at,expires_at)
        VALUES (1,:code,:code,:status,'Eva','eva@example.org','000000',2,
                '2099-02-01','2099-02-03','es','2099-01-01','2099-01-03')
    """)
    with db.engine.begin() as connection:
        for index, status in enumerate(statuses):
            connection.execute(statement, {'code': f'QA-{index}', 'status': status})


def snapshot():
    with db.engine.connect() as connection:
        names = sa.inspect(connection).get_table_names()
        return {name: connection.exec_driver_sql(f'SELECT * FROM "{name}" ORDER BY 1').all()
                for name in names if name not in ('alembic_version', 'pre_reservations', 'camping_services')}


def query(sql):
    with db.engine.connect() as connection:
        return connection.exec_driver_sql(sql).all()


def test_one_time_cleanup_keeps_other_data_and_restores_only_occupied_units(previous_site):
    # Hay más reservas que cupos. Ninguna del sistema anterior debe bloquear la limpieza.
    book('pendiente', 'pending', 'confirmado', 'active', 'completado', 'expirado', 'archivado_admin')
    before = snapshot()
    upgrade(*CLEAN, 'a13c57be924d')
    assert query('SELECT version_num FROM alembic_version') == [('a13c57be924d',)]
    assert query('SELECT id FROM pre_reservations') == []
    assert snapshot() == before
    assert query('SELECT slug,price,capacity,total_units,available_units,is_active '
                 'FROM camping_services ORDER BY id') == [
        ('bosque', 2500, 4, 5, 3, 1), ('rio', 700, 3, 9, 0, 0),
    ]
    book('confirmado')
    upgrade(*CLEAN)
    assert query('SELECT code,status FROM pre_reservations') == [('QA-0', 'confirmado')]
    assert query('SELECT available_units FROM camping_services WHERE id = 1') == [(3,)]
    assert query('SELECT session_version FROM admin_users') == [(0,)]
    assert query('SELECT details FROM activity_logs') == [('Registro anterior',)]


def test_regular_upgrade_keeps_bookings(previous_site):
    book('confirmed', 'expired')
    upgrade()
    assert query('SELECT code,status FROM pre_reservations ORDER BY id') == [
        ('QA-0', 'confirmado'), ('QA-1', 'expirado'),
    ]


def test_cleanup_handles_an_empty_site(previous_site):
    upgrade(*CLEAN)
    assert query('SELECT id FROM pre_reservations') == []
    assert query('SELECT available_units FROM camping_services ORDER BY id') == [(1,), (0,)]


def test_booking_policy_upgrade_preserves_all_rows_and_existing_schema(previous_site):
    upgrade('7c3e7b894ba2')
    book('pendiente', 'confirmado', 'activo', 'completado', 'expirado', 'archivado_admin')
    def existing():
        inspector = sa.inspect(db.engine)
        return {name: (query(f'SELECT * FROM "{name}" ORDER BY 1'),
                       [(col['name'], str(col['type']), col['nullable']) for col in inspector.get_columns(name)])
                for name in inspector.get_table_names() if name not in ('alembic_version', 'camping_booking_policy')}
    before = existing()
    upgrade('b62fe38cd190')
    assert existing() == before
    assert query('SELECT hold_hours,advance_months,version FROM camping_booking_policy') == [(24, None, 0)]
    downgrade = current_app.test_cli_runner().invoke(args=['db', 'downgrade', '7c3e7b894ba2'])
    assert downgrade.exit_code == 0 and existing() == before
    upgrade('b62fe38cd190')
    assert existing() == before


def test_news_is_additive_and_reversible(previous_site):
    upgrade('b62fe38cd190')
    book('pendiente', 'confirmado')
    def prior_tables():
        inspector = sa.inspect(db.engine)
        return {name: (query(f'SELECT * FROM "{name}" ORDER BY 1'), str(inspector.get_columns(name)))
                for name in inspector.get_table_names() if name not in ('alembic_version', 'camping_news')}

    before = prior_tables()
    upgrade()
    assert query('SELECT version_num FROM alembic_version') == [('9d73ac1be602',)]
    assert query('SELECT * FROM camping_news') == []
    assert prior_tables() == before
    downgrade = current_app.test_cli_runner().invoke(args=['db', 'downgrade', 'b62fe38cd190'])
    assert downgrade.exit_code == 0 and prior_tables() == before
    upgrade()
    assert prior_tables() == before
