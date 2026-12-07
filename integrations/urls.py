from django.urls import path

from .views import ExternalWeatherView

urlpatterns = [path("external-weather/", ExternalWeatherView.as_view(), name="external-weather")]
