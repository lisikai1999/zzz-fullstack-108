from django.db import models


class Vehicle(models.Model):
    name = models.CharField(max_length=100)
    plate = models.CharField(max_length=20, unique=True)
    latitude = models.FloatField(default=39.9042)
    longitude = models.FloatField(default=116.4074)
    cabin_temp = models.FloatField(default=4.0)
    ambient_temp = models.FloatField(default=30.0)

    # Real physical parameters for thermal model
    insulation_u = models.FloatField(default=0.4, help_text="W/(m²·K) wall U-value")
    surface_area = models.FloatField(default=20.0, help_text="m² cargo box exterior")
    cargo_mass_kg = models.FloatField(default=500.0, help_text="kg total cargo + packaging")
    cargo_specific_heat = models.FloatField(default=3500.0, help_text="J/(kg·K) effective")
    cabin_mass_equiv = models.FloatField(default=150.0, help_text="kg cabin thermal mass")
    refrigeration_power = models.FloatField(default=2000.0, help_text="W cooling capacity")

    fuel_hours_remaining = models.FloatField(default=6.0)
    max_fuel_hours = models.FloatField(default=8.0)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def ua(self):
        """Overall thermal conductance [W/K]."""
        return self.insulation_u * self.surface_area

    @property
    def thermal_capacity(self):
        """Total thermal capacity [J/K]."""
        return self.cargo_mass_kg * self.cargo_specific_heat + self.cabin_mass_equiv * 1000.0

    def __str__(self):
        return f"{self.name} ({self.plate})"


class TemperatureRecord(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name='records')
    temperature = models.FloatField()
    timestamp = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']
        indexes = [
            models.Index(fields=['vehicle', 'timestamp']),
        ]


class BreachEvent(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name='breaches')
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)
    duration_minutes = models.FloatField(default=0)
    max_deviation = models.FloatField(default=0)
    threshold_violated = models.CharField(max_length=10, choices=[
        ('upper', 'Upper (>8°C)'),
        ('lower', 'Lower (<2°C)'),
    ])
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['-start_time']

    def __str__(self):
        return f"{self.vehicle.plate} breach at {self.start_time}"


class ColdStoragePoint(models.Model):
    name = models.CharField(max_length=100)
    latitude = models.FloatField()
    longitude = models.FloatField()
    available = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class RoutePoint(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name='route_points')
    latitude = models.FloatField()
    longitude = models.FloatField()
    order = models.IntegerField()
    is_cold_storage = models.BooleanField(default=False)
    arrival_minutes = models.FloatField(default=0)
    predicted_temp = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['vehicle', 'order']
