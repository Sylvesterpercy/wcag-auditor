from django.contrib import admin
from .models import Report

@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ('project', 'format', 'status', 'created_at')
    list_filter = ('format', 'status')
