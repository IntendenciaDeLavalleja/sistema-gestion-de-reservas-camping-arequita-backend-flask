from datetime import date, datetime

import pytest
from flask import Flask

from app.extensions import db
from app.models.camping import CampingService, PreReservation
from app.services.reservation_service import get_camping_availability


@pytest.fixture
def cabin():
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    db.init_app(app)
    with app.app_context():
        db.create_all()
        service = CampingService(
            slug='cabana-bosque', service_type='cabin',
            name_es='Cabaña del bosque', name_en='Forest Cabin', name_pt='Cabana da floresta',
            description_es='Cabaña', description_en='Cabin', description_pt='Cabana',
            total_units=3, available_units=2, capacity=4, is_active=True,
        )
        db.session.add(service)
        db.session.commit()
        yield service


def add_stays(cabin, *ranges):
    for index, (start, end, status) in enumerate(ranges):
        db.session.add(PreReservation(
            service_id=cabin.id, code=f'ARQ-FIX-{index}', confirmation_token=f'fixture-{index}',
            full_name='Reserva de prueba', email='fixture@example.test', phone='000000',
            check_in=date.fromisoformat(start), check_out=date.fromisoformat(end),
            status=status, expires_at=datetime(9999, 1, 1),
        ))
    db.session.commit()


def test_checkout_day_is_free_and_pending_requests_hold_stock(cabin):
    add_stays(
        cabin,
        ('2027-02-01', '2027-02-03', 'confirmado'),
        ('2027-02-02', '2027-02-04', 'pendiente'),
        ('2027-02-02', '2027-02-04', 'archivado_admin'),
    )

    result, = get_camping_availability(date(2027, 2, 1), date(2027, 2, 5))

    assert result['bookable_units'] == 2
    assert result['available_units'] == 0
    assert result['days'] == [
        {'date': '2027-02-01', 'available_units': 1},
        {'date': '2027-02-02', 'available_units': 0},
        {'date': '2027-02-03', 'available_units': 1},
        {'date': '2027-02-04', 'available_units': 2},
    ]


def test_available_units_for_stay_follow_the_busiest_night(cabin):
    add_stays(
        cabin,
        ('2027-02-01', '2027-02-02', 'activo'),
        ('2027-02-02', '2027-02-04', 'confirmado'),
        ('2027-02-03', '2027-02-04', 'confirmado'),
    )

    earlier, = get_camping_availability(date(2027, 2, 1), date(2027, 2, 3), service_id=cabin.id)
    later, = get_camping_availability(date(2027, 2, 1), date(2027, 2, 4), service_id=cabin.id)

    assert earlier['available_units'] == 1
    assert later['available_units'] == 0
