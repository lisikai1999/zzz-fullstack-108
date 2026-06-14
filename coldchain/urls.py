from django.contrib import admin
from django.urls import path
from monitor import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", views.dashboard, name="dashboard"),
    path("api/vehicles/", views.api_vehicles, name="api_vehicles"),
    path("api/vehicles/<int:vehicle_id>/temperature/", views.api_temperature_data, name="api_temperature"),
    path("api/vehicles/<int:vehicle_id>/breaches/", views.api_breach_events, name="api_breaches"),
    path("api/vehicles/<int:vehicle_id>/predict/", views.api_thermal_prediction, name="api_predict"),
    path("api/vehicles/<int:vehicle_id>/route/", views.api_route_plan, name="api_route"),
    path("api/cold-storages/", views.api_cold_storages, name="api_cold_storages"),
]
