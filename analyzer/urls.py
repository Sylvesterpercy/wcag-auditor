from django.urls import path
from . import views

app_name = 'analyzer'

urlpatterns = [
    path('project/<int:pk>/run/', views.run_analysis, name='run_analysis'),
    path('page/<int:pk>/', views.page_report, name='page_report'),
]
