from django.contrib import admin
from monitor.models import Vehicle, TemperatureRecord, BreachEvent, ColdStoragePoint, RoutePoint


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ['name', 'plate', 'cabin_temp', 'fuel_hours_remaining']


@admin.register(TemperatureRecord)
class TemperatureRecordAdmin(admin.ModelAdmin):
    list_display = ['vehicle', 'temperature', 'timestamp']
    list_filter = ['vehicle']


@admin.register(BreachEvent)
class BreachEventAdmin(admin.ModelAdmin):
    list_display = ['vehicle', 'threshold_violated', 'duration_minutes', 'max_deviation', 'start_time']
    list_filter = ['vehicle', 'threshold_violated']


@admin.register(ColdStoragePoint)
class ColdStoragePointAdmin(admin.ModelAdmin):
    list_display = ['name', 'latitude', 'longitude', 'available']


@admin.register(RoutePoint)
class RoutePointAdmin(admin.ModelAdmin):
    list_display = ['vehicle', 'order', 'is_cold_storage', 'arrival_minutes']
    list_filter = ['vehicle']
