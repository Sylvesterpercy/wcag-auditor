from django.contrib import admin
from .models import Project, Page

@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ('domain', 'wcag_level', 'status', 'created_at')
    list_filter = ('status', 'wcag_level')

@admin.register(Page)
class PageAdmin(admin.ModelAdmin):
    list_display = ('url', 'project', 'status', 'status_code', 'crawled_at')
    list_filter = ('status',)
    search_fields = ('url',)
