import time
from celery import shared_task
from bs4 import BeautifulSoup
from django.db.models import Count
from .models import Project, Page
from .engine import CrawlerEngine


@shared_task(bind=True)
def crawl_project(self, project_id):
    try:
        project = Project.objects.get(pk=project_id)
        project.status = 'crawling'
        project.save()

        CrawlerEngine(project).run()

        project.status = 'done'
        project.save()
    except Exception as exc:
        Project.objects.filter(pk=project_id).update(status='failed')
        raise self.retry(exc=exc, countdown=10, max_retries=2)


@shared_task(bind=True)
def fast_scan(self, project_id):
    try:
        project = Project.objects.get(pk=project_id)
        project.status = 'crawling'
        project.current_phase = 1
        project.pages_crawled = 0
        project.pages_analyzed = 0
        project.total_pages_count = 0
        project.save()

        engine = CrawlerEngine(project)
        engine.run(on_page_saved=lambda n: Project.objects.filter(pk=project_id).update(pages_crawled=n))

        total_pages = project.pages.count()
        if total_pages == 0 or project.pages.filter(status='failed').count() == total_pages:
            project.status = 'failed'
            project.save()
            return

        Project.objects.filter(pk=project_id).update(
            pages_crawled=total_pages,
            total_pages_count=total_pages,
        )

        from analyzer.engine import AnalyzerEngine
        project.status = 'analyzing'
        project.current_phase = 2
        project.save()

        analyzed_count = 0
        for page in project.pages.filter(status='crawled'):
            try:
                snapshot = page.html_snapshot or ''
                if snapshot.strip().startswith('<'):
                    AnalyzerEngine(page, project.wcag_level).run()
                page.status = 'analyzed'
                page.save()
            except Exception:
                page.status = 'analyzed'
                page.save()
            finally:
                analyzed_count += 1
                Project.objects.filter(pk=project_id).update(pages_analyzed=analyzed_count)

        project.status = 'done'
        project.save()

    except Exception as exc:
        Project.objects.filter(pk=project_id).update(status='failed')
        raise self.retry(exc=exc, countdown=10, max_retries=2)


@shared_task(bind=True)
def crawl_and_analyze(self, project_id):
    try:
        project = Project.objects.get(pk=project_id)
        project.status = 'crawling'
        project.current_phase = 1
        project.pages_crawled = 0
        project.pages_analyzed = 0
        project.total_pages_count = 0
        project.save()

        engine = CrawlerEngine(project)
        engine.run(on_page_saved=lambda n: Project.objects.filter(pk=project_id).update(pages_crawled=n))

        total_pages = project.pages.count()
        if total_pages == 0 or project.pages.filter(status='failed').count() == total_pages:
            project.status = 'failed'
            project.save()
            return

        Project.objects.filter(pk=project_id).update(pages_crawled=total_pages)

        from analyzer.engine import AnalyzerEngine
        from analyzer.models import Issue, Rule
        from llm.service import explain_and_fix

        project.status = 'analyzing'
        project.total_pages_count = total_pages
        project.pages_analyzed = 0
        project.current_phase = 2
        project.save()

        rule_cache = {}
        analyzed_count = 0

        for page in project.pages.filter(status='crawled'):
            try:
                snapshot = page.html_snapshot or ''
                if snapshot.strip().startswith('<'):
                    AnalyzerEngine(page, project.wcag_level).run()
                page.status = 'analyzed'
                page.save()
            except Exception:
                page.status = 'analyzed'
                page.save()
            finally:
                analyzed_count += 1
                Project.objects.filter(pk=project_id).update(pages_analyzed=analyzed_count)

        # only enrich the top 5 most common critical/serious rules to keep API calls low
        Project.objects.filter(pk=project_id).update(current_phase=3)

        top_rule_ids = (
            Issue.objects.filter(page__project=project, severity__in=['critical', 'serious'])
            .values('rule__wcag_id')
            .annotate(count=Count('id'))
            .order_by('-count')[:5]
            .values_list('rule__wcag_id', flat=True)
        )

        for issue in Issue.objects.filter(
            page__project=project,
            rule__wcag_id__in=top_rule_ids,
            ai_explanation=''
        ).select_related('rule'):
            rule_id = issue.rule.wcag_id
            if rule_id not in rule_cache:
                try:
                    rule_cache[rule_id] = explain_and_fix(
                        issue.rule.wcag_id, issue.rule.title,
                        issue.message, issue.element_snippet,
                    )
                    time.sleep(1)
                except Exception:
                    rule_cache[rule_id] = {'explanation': '', 'fix': ''}

            issue.ai_explanation = rule_cache[rule_id]['explanation']
            issue.ai_fix = rule_cache[rule_id]['fix']
            issue.save(update_fields=['ai_explanation', 'ai_fix'])

        from analyzer.models import PageResult
        from llm.service import generate_audit_summary, generate_ada_narrative

        Project.objects.filter(pk=project_id).update(current_phase=4)

        pass_count = PageResult.objects.filter(page__project=project, compliance_status='pass').count()
        fail_count = PageResult.objects.filter(page__project=project, compliance_status='fail').count()
        partial_count = PageResult.objects.filter(page__project=project, compliance_status='partial').count()
        total_issues = Issue.objects.filter(page__project=project).count()
        compliance_pct = round((pass_count + partial_count) / total_pages * 100, 1) if total_pages > 0 else 0

        top_rules = (
            Issue.objects.filter(page__project=project)
            .values('rule__title')
            .annotate(count=Count('id'))
            .order_by('-count')[:3]
        )
        top_issues_str = ', '.join(r['rule__title'] for r in top_rules)

        project.ai_audit_summary = generate_audit_summary(
            project.domain, project.wcag_level,
            total_pages, pass_count, fail_count,
            total_issues, top_issues_str
        )
        project.ai_ada_narrative = generate_ada_narrative(
            project.domain, project.wcag_level,
            compliance_pct, top_issues_str
        )
        project.status = 'done'
        project.save()

    except Exception as exc:
        Project.objects.filter(pk=project_id).update(status='failed')
        raise self.retry(exc=exc, countdown=10, max_retries=2)


@shared_task(bind=True)
def retry_failed_pages(self, project_id):
    try:
        project = Project.objects.get(pk=project_id)
        failed_pages = list(project.pages.filter(status='failed'))

        if not failed_pages:
            return

        from crawler.engine import CrawlerEngine
        from analyzer.engine import AnalyzerEngine
        from django.utils import timezone

        engine = CrawlerEngine(project)

        for page in failed_pages:
            _, status_code, html = engine._fetch_url(page.url)
            if html:
                page.html_snapshot = html
                page.status = 'crawled'
                page.status_code = status_code
                page.crawled_at = timezone.now()
                page.save()

        for page in project.pages.filter(status='crawled'):
            try:
                if page.html_snapshot.strip().startswith('<'):
                    AnalyzerEngine(page, project.wcag_level).run()
                page.status = 'analyzed'
                page.save()
            except Exception:
                page.status = 'analyzed'
                page.save()

    except Exception as exc:
        raise self.retry(exc=exc, countdown=10, max_retries=2)
