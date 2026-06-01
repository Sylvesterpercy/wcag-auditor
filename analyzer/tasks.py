import logging
from celery import shared_task
from crawler.models import Project, Page
from analyzer.engine import AnalyzerEngine

logger = logging.getLogger(__name__)


@shared_task(bind=True)
def analyze_project(self, project_id):
    try:
        project = Project.objects.get(pk=project_id)
        pages = project.pages.filter(status='crawled')
        logger.info(f'Starting analysis for project {project_id} with {pages.count()} crawled pages')
        
        for page in pages:
            try:
                engine = AnalyzerEngine(page, project.wcag_level)
                engine.run()
                page.status = 'analyzed'
                page.save()
            except Exception as page_exc:
                logger.exception(f'Error analyzing page {page.url}')
                page.status = 'failed'
                page.save()
        
        project.status = 'done'
        project.save()
        logger.info(f'Completed analysis for project {project_id}')
    except Project.DoesNotExist:
        logger.error(f'Project {project_id} not found')
        raise
    except Exception as exc:
        logger.exception(f'Error during project analysis {project_id}')
        Project.objects.filter(pk=project_id).update(status='failed')
        raise self.retry(exc=exc, countdown=10, max_retries=2)
