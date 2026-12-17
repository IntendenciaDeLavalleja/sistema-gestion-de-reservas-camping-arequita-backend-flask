from datetime import date, time, timedelta
from pathlib import Path

import click
from flask.cli import with_appcontext

from app.extensions import db
from app.models.agenda import Locality, Procedure, AppointmentSlot
from app.models.camping import Amenity, CampingService, HeroImage, ServiceImage, ServiceTestimonial
from app.services.cache_service import cache_service


PHOTO_DIRECTORY = Path(__file__).resolve().parents[1] / 'public' / 'arequita'
LEGACY_DEMO_RENTALS = {
    'cabana-sierra-premium': 'Cabaña Sierra Premium',
    'parcela-motorhome-deluxe': 'Parcela Motorhome Deluxe',
    'parcela-premium-sombra': 'Parcela Premium con Sombra',
}
LEGACY_DEMO_HERO_URLS = {
    'https://images.unsplash.com/photo-1571863533956-01c88e79957e?w=1920&q=80',
    'https://images.unsplash.com/photo-1464822759023-fed622ff2c3b?w=1920&q=80',
    'https://images.unsplash.com/photo-1501785888041-af3ef285b470?w=1920&q=80',
}


# Public catalog of campingarequita.uy, with local copies of the official galleries.
CAMPING_RENTALS = {
    'cabana-premium': {
        'service_type': 'cabin',
        'name_es': 'Cabañas Nuevas para 6 Personas',
        'name_en': 'New Cabins for 6 Guests',
        'name_pt': 'Cabanas Novas para 6 Pessoas',
        'description_es': 'Cabañas para seis personas con dos dormitorios, aire acondicionado, cocina equipada, estufa a leña y baño completo.',
        'description_en': 'Six-person cabins with two bedrooms, air conditioning, a full kitchen, a wood stove and a bathroom.',
        'description_pt': 'Cabanas para seis pessoas com dois quartos, ar-condicionado, cozinha equipada, fogão a lenha e banheiro completo.',
        'price': 5000,
        'capacity': 6,
        'total_units': 4,
        'amenities': ('bbq', 'shower', 'pool', 'electricity', 'ac', 'kitchen', 'bathroom'),
    },
    'camping-mayores-10-anos': {
        'service_type': 'camping',
        'name_es': 'Área de Camping',
        'name_en': 'Camping Area',
        'name_pt': 'Área de Acampamento',
        'description_es': 'Parcela para acampar en el predio, para visitantes mayores de 10 años.',
        'description_en': 'A pitch on the campground for guests aged 10 and over.',
        'description_pt': 'Espaço para acampar no complexo, destinado a visitantes maiores de 10 anos.',
        'price': 200,
        'capacity': 6,
        'total_units': 200,
        'amenities': ('bbq', 'electricity'),
    },
    'casa-rodante-por-noche': {
        'service_type': 'motorhome',
        'name_es': 'Casa rodante',
        'name_en': 'Motorhome Stay per Night',
        'name_pt': 'Diária para Motorhome',
        'description_es': 'Estadía por noche con tu propia casa rodante y acceso a los servicios del camping.',
        'description_en': 'An overnight pitch for your motorhome with access to campsite services.',
        'description_pt': 'Diária para seu motorhome com acesso aos serviços do camping.',
        'price': 500,
        'capacity': 6,
        'total_units': 20,
        'amenities': ('electricity',),
    },
    'cabana-mini': {
        'service_type': 'cabin',
        'name_es': 'Cabaña Mini para 2 personas (sin ducha)',
        'name_en': 'Mini Cabin for 2 people (no shower)',
        'name_pt': 'Cabana Mini para 2 pessoas (sem chuveiro)',
        'description_es': 'Cabaña de ladrillo para dos personas, con baño privado sin ducha, heladera y jarra eléctrica.',
        'description_en': 'A brick cabin for two with a private bathroom without a shower, a fridge and a kettle.',
        'description_pt': 'Cabana de tijolos para duas pessoas com banheiro privativo sem chuveiro, geladeira e chaleira elétrica.',
        'price': 1300,
        'capacity': 2,
        'total_units': 10,
        'amenities': ('electricity', 'bathroom'),
    },
}


def _photo_urls(prefix):
    return [f'/public/arequita/{photo.name}' for photo in sorted(PHOTO_DIRECTORY.glob(f'{prefix}-*.webp'))]

@click.command('seed-data')
@with_appcontext
def seed_data():
    """Carga los datos iniciales de la agenda y del Camping Arequita."""
    
    # 1. Crear Localidades
    municipalidades = [
        "Palacio Municipal (Minas)",
        "Municipio de Solís de Mataojo",
        "Municipio de José Pedro Varela",
        "Municipio de Mariscala"
    ]
    
    locality_objs = []
    for name in municipalidades:
        loc = Locality.query.filter_by(name=name).first()
        if not loc:
            loc = Locality(name=name)
            db.session.add(loc)
        locality_objs.append(loc)
    
    db.session.commit()
    print(f"Localidades creadas: {len(locality_objs)}")

    # 2. Crear Trámites
    tramites = [
        ("Renovación de Libreta de Conducir", "Tránsito", "Cédula vigente, examen médico, libreta anterior."),
        ("Solicitud de Carnet de Manipulación", "Higiene", "Cédula de identidad, foto carnet."),
        ("Pago de Patente de Rodados", "Tributaria", "Número de padrón, recibo anterior."),
        ("Permiso de Construcción", "Arquitectura", "Planos aprobados, firma de profesional."),
        ("Solicitud de Contenedor", "Servicios", "Dirección exacta, recibo de contribución.")
    ]
    
    procedure_objs = []
    for name, cat, desc in tramites:
        proc = Procedure.query.filter_by(name=name).first()
        if not proc:
            proc = Procedure(name=name, category=cat, description=desc)
            db.session.add(proc)
        procedure_objs.append(proc)
    
    db.session.commit()
    print(f"Trámites creados: {len(procedure_objs)}")

    # 3. Crear algunos slots de ejemplo para los próximos 7 días
    slots_count = 0
    today = date.today()
    
    for i in range(1, 8):
        current_date = today + timedelta(days=i)
        # Solo días de semana
        if current_date.weekday() >= 5: continue
        
        for loc in locality_objs:
            for proc in procedure_objs:
                # 3 turnos por mañana
                for hour in [9, 10, 11]:
                    slot_time = time(hour, 0)
                    # Evitar duplicados
                    exists = AppointmentSlot.query.filter_by(
                        locality_id=loc.id, 
                        procedure_id=proc.id,
                        date=current_date,
                        time=slot_time
                    ).first()
                    
                    if not exists:
                        slot = AppointmentSlot(
                            locality_id=loc.id,
                            procedure_id=proc.id,
                            date=current_date,
                            time=slot_time,
                            max_capacity=2
                        )
                        db.session.add(slot)
                        slots_count += 1
                        
    db.session.commit()
    print(f"Slots de agenda creados: {slots_count}")

    # Replace the old demo catalog while preserving its records for any existing reservations.
    services = CampingService.query.all()
    legacy_demo = (
        {service.slug: service.name_es for service in services} == LEGACY_DEMO_RENTALS
        and not any(service.images.first() for service in services)
    )
    if not services or legacy_demo:
        for service in services:
            service.is_active = False

        amenity_specs = {
            'bbq': ('Parrilla', 'Grill', 'Churrasqueira', '🍖'),
            'shower': ('Ducha', 'Shower', 'Chuveiro', '🚿'),
            'pool': ('Piscina', 'Swimming Pool', 'Piscina', '🏊'),
            'electricity': ('Energía Eléctrica', 'Electricity', 'Energia Elétrica', '🔌'),
            'ac': ('Aire Acondicionado', 'Air Conditioning', 'Ar-Condicionado', '🍃'),
            'kitchen': ('Cocina', 'Kitchen', 'Cozinha', '🍳'),
            'bathroom': ('Baño', 'Bathroom', 'Banheiro', '🚽'),
        }
        amenities = {}
        for key, (name_es, name_en, name_pt, icon) in amenity_specs.items():
            amenity = Amenity.query.filter_by(name_es=name_es).order_by(Amenity.id).first()
            if amenity is None:
                amenity = Amenity(name_es=name_es, name_en=name_en, name_pt=name_pt, icon=icon)
                db.session.add(amenity)
            amenities[key] = amenity

        services = []
        for slug, rental in CAMPING_RENTALS.items():
            fields = dict(rental)
            amenity_keys = fields.pop('amenities')
            service = CampingService(
                slug=slug,
                available_units=fields['total_units'],
                is_active=True,
                **fields,
            )
            service.amenities = [amenities[key] for key in amenity_keys]
            db.session.add(service)
            services.append(service)

    for service in services:
        if service.slug in CAMPING_RENTALS and not service.images.first():
            for index, url in enumerate(_photo_urls(service.slug)):
                service.images.append(ServiceImage(url=url, sort_order=index))

    hero_images = HeroImage.query.all()
    legacy_images = [image for image in hero_images if image.url in LEGACY_DEMO_HERO_URLS]
    for image in legacy_images:
        db.session.delete(image)
    if len(legacy_images) == len(hero_images):
        for index, url in enumerate(_photo_urls('portada')):
            db.session.add(HeroImage(url=url, sort_order=index, is_active=True))

    if ServiceTestimonial.query.count() == 0:
        first_service = next((service for service in services if service.is_active), None)
        if first_service:
            db.session.add(ServiceTestimonial(
                service_id=first_service.id,
                author_name='María González',
                comment_es='Excelente experiencia, volveríamos sin dudas.',
                comment_en='Excellent experience, we would definitely come back.',
                comment_pt='Experiência excelente, voltaríamos com certeza.',
                is_published=True,
            ))

    db.session.commit()
    cache_service.clear_prefix('public_')
    print("¡Base de datos populada exitosamente!")
