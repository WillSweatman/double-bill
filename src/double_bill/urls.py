from django.urls import path

from double_bill.catalogue import views

urlpatterns = [
    path("", views.search, name="search"),
    path("film/<int:tmdb_id>/", views.film_detail, name="film"),
]
