import random
import math
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from monitor.models import Vehicle, TemperatureRecord, ColdStoragePoint, BreachEvent, RoutePoint
from monitor.services.vrp_solver import plan_route, save_route


class Command(BaseCommand):
    help = 'Seed database with demo vehicles, temperature records, and cold storage points'

    def handle(self, *args, **options):
        Vehicle.objects.all().delete()
        TemperatureRecord.objects.all().delete()
        ColdStoragePoint.objects.all().delete()
        BreachEvent.objects.all().delete()
        RoutePoint.objects.all().delete()

        vehicles = [
            Vehicle.objects.create(
                name='京A冷链1号', plate='京A12345',
                latitude=39.9142, longitude=116.3974,
                cabin_temp=5.2, ambient_temp=32.0,
                insulation_u=0.4, surface_area=20.0,
                cargo_mass_kg=500, cargo_specific_heat=3500,
                cabin_mass_equiv=150, refrigeration_power=2000,
                fuel_hours_remaining=5.5, max_fuel_hours=8.0,
            ),
            Vehicle.objects.create(
                name='京B冷链2号', plate='京B67890',
                latitude=39.9542, longitude=116.4274,
                cabin_temp=3.8, ambient_temp=28.0,
                insulation_u=0.35, surface_area=18.0,
                cargo_mass_kg=400, cargo_specific_heat=3500,
                cabin_mass_equiv=120, refrigeration_power=1800,
                fuel_hours_remaining=3.2, max_fuel_hours=8.0,
            ),
            Vehicle.objects.create(
                name='京C冷链3号', plate='京C11111',
                latitude=39.8742, longitude=116.4574,
                cabin_temp=7.5, ambient_temp=38.0,
                # Worse insulation + heavy cargo = breach risk on long segments
                insulation_u=0.7, surface_area=22.0,
                cargo_mass_kg=300, cargo_specific_heat=3500,
                cabin_mass_equiv=100, refrigeration_power=1500,
                fuel_hours_remaining=1.5, max_fuel_hours=8.0,
            ),
        ]

        cold_storages = [
            ColdStoragePoint.objects.create(name='朝阳冷库', latitude=39.9300, longitude=116.4600),
            ColdStoragePoint.objects.create(name='海淀冷库', latitude=39.9600, longitude=116.3200),
            ColdStoragePoint.objects.create(name='丰台冷库', latitude=39.8600, longitude=116.3500),
            ColdStoragePoint.objects.create(name='通州冷库', latitude=39.9100, longitude=116.6600),
        ]

        now = timezone.now()
        for vehicle in vehicles:
            records = []
            base_temp = vehicle.cabin_temp - 1.0
            for i in range(288):
                ts = now - timedelta(minutes=(288 - i) * 5)
                hour = ts.hour

                temp = base_temp + random.gauss(0, 0.3)

                if vehicle.plate == '京C11111' and 60 <= i <= 75:
                    temp = 9.0 + random.gauss(0, 0.5)
                elif vehicle.plate == '京C11111' and 180 <= i <= 195:
                    temp = 8.5 + random.gauss(0, 0.4)

                if random.random() < 0.02:
                    temp += random.uniform(3, 6)

                temp += 0.5 * math.sin(2 * math.pi * hour / 24)
                temp = max(-1, min(15, temp))
                records.append(TemperatureRecord(
                    vehicle=vehicle, temperature=round(temp, 2), timestamp=ts
                ))
            TemperatureRecord.objects.bulk_create(records)

        # Delivery points with time windows (tw_start, tw_end in minutes from departure)
        delivery_sets = [
            [
                {'lat': 39.93, 'lon': 116.42, 'name': '社区医院A', 'tw_end': 60},
                {'lat': 39.95, 'lon': 116.45, 'name': '疾控中心B', 'tw_end': 90},
                {'lat': 39.97, 'lon': 116.38, 'name': '儿童医院C', 'tw_end': 120},
                {'lat': 39.88, 'lon': 116.44, 'name': '卫生站D', 'tw_end': 150},
                {'lat': 39.92, 'lon': 116.50, 'name': '社区医院E', 'tw_end': 180},
            ],
            [
                {'lat': 39.96, 'lon': 116.40, 'name': '接种点F', 'tw_end': 45},
                {'lat': 39.94, 'lon': 116.35, 'name': '社区医院G', 'tw_end': 90},
                {'lat': 39.98, 'lon': 116.42, 'name': '疾控中心H', 'tw_end': 120},
            ],
            [
                # Vehicle 3: long route in hot weather with weak cooling → should trigger cold storage insertion
                {'lat': 39.86, 'lon': 116.40, 'name': '接种点I', 'tw_end': 60},
                {'lat': 39.89, 'lon': 116.48, 'name': '卫生站J', 'tw_end': 120},
                {'lat': 39.91, 'lon': 116.52, 'name': '社区医院K', 'tw_end': 180},
                {'lat': 39.85, 'lon': 116.55, 'name': '接种点L', 'tw_end': 240},
                {'lat': 39.82, 'lon': 116.60, 'name': '卫生站M', 'tw_end': 300},
                {'lat': 39.78, 'lon': 116.45, 'name': '接种点N', 'tw_end': 360},
            ],
        ]

        for vehicle, deliveries in zip(vehicles, delivery_sets):
            result = plan_route(vehicle, deliveries)
            save_route(vehicle, result)

        self.stdout.write(self.style.SUCCESS(
            f'Created {len(vehicles)} vehicles, {288 * len(vehicles)} temperature records, '
            f'{len(cold_storages)} cold storage points, and thermal-aware routes.'
        ))
