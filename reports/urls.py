from django.urls import path
from . import views

app_name = 'reports'

urlpatterns = [
    path('project/<int:pk>/', views.project_report, name='project_report'),
    path('project/<int:pk>/export/<str:format>/', views.export_report, name='export_report'),
    path('all/', views.all_reports, name='all_reports'),
    path('recent/', views.recent_scans, name='recent_scans'),
    path('failed/', views.failed_audits, name='failed_audits'),
]
