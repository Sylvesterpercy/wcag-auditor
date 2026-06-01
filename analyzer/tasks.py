from celery import shared_task
from crawler.models import Project, Page
from analyzer.engine import AnalyzerEngine


@shared_task(bind=True)
def analyze_project(self, project_id):
    try:
        project = Project.objects.get(pk=project_id)
        pages = project.pages.filter(status='crawled')
        for page in pages:
            engine = AnalyzerEngine(page, project.wcag_level)
            engine.run()
            page.status = 'analyzed'
            page.save()
        project.status = 'done'
        project.save()
    except Exception as exc:
        Project.objects.filter(pk=project_id).update(status='failed')
        raise self.retry(exc=exc, countdown=10, max_retries=2)
