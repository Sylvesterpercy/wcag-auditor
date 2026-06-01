from django.urls import path
from . import views

app_name = 'crawler'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('project/new/', views.create_project, name='create_project'),
    path('project/<int:pk>/', views.project_detail, name='project_detail'),
    path('project/<int:pk>/scan/', views.start_scan, name='start_scan'),
    path('project/<int:pk>/fastscan/', views.start_fast_scan, name='start_fast_scan'),
    path('project/<int:pk>/rescan/', views.rescan_project, name='rescan_project'),
    path('project/<int:pk>/retry/', views.retry_failed, name='retry_failed'),
    path('project/<int:pk>/delete/', views.delete_project, name='delete_project'),
    path('project/<int:pk>/progress/', views.project_progress, name='project_progress'),
]
