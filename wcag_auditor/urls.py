from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('accounts.urls')),
    path('', include('crawler.urls')),
    path('reports/', include('reports.urls')),
    path('analyzer/', include('analyzer.urls')),
]
