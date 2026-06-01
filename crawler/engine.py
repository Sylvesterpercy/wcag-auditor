import logging
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, urldefrag
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from django.utils import timezone
from django.conf import settings
from .models import Page

logger = logging.getLogger(__name__)


class CrawlerEngine:
    def __init__(self, project):
        self.project = project
        self.base_url = project.domain.rstrip('/')
        self.base_domain = urlparse(self.base_url).netloc
        self.max_depth = project.max_depth
        self.max_pages = project.max_pages
        self.visited = set()
        self.visited_lock = Lock()
        self.timeout = getattr(settings, 'CRAWLER_TIMEOUT', 10)  # Changed from 6 to match settings.py
        self.workers = getattr(settings, 'CRAWLER_WORKERS', 5)

        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
        })

    def normalize_url(self, url):
        url, _ = urldefrag(url)
        parsed = urlparse(url)
        path = parsed.path.rstrip('/') or '/'
        return parsed._replace(path=path, query='').geturl()

    def is_internal(self, url):
        return urlparse(url).netloc == self.base_domain

    def get_links(self, html, current_url):
        soup = BeautifulSoup(html, 'lxml')
        links = set()
        for tag in soup.find_all('a', href=True):
            full_url = urljoin(current_url, tag['href'])
            normalized = self.normalize_url(full_url)
            if self.is_internal(normalized):
                links.add(normalized)
        return links

    def _fetch_url(self, url):
        # no DB calls here — runs inside threads
        try:
            resp = self.session.get(url, timeout=(4, self.timeout), allow_redirects=True)
            content_type = resp.headers.get('Content-Type', '')
            if 'text/html' not in content_type:
                logger.debug(f'Skipping non-HTML content from {url}: {content_type}')
                return url, resp.status_code, ''
            html = resp.text
            if len(html) > 500_000:
                logger.warning(f'HTML from {url} truncated from {len(html)} to 500000 bytes')
                html = html[:500_000]
            return url, resp.status_code, html
        except requests.Timeout:
            logger.warning(f'Timeout fetching {url}')
            return url, None, None
        except requests.RequestException as e:
            logger.warning(f'Request error fetching {url}: {str(e)}')
            return url, None, None
        except Exception as e:
            logger.exception(f'Unexpected error fetching {url}: {str(e)}')
            return url, None, None

    def run(self, on_page_saved=None):
        frontier = [(self.base_url, 0)]
        self.visited.add(self.base_url)
        pages_crawled = 0

        while frontier and pages_crawled < self.max_pages:
            remaining = self.max_pages - pages_crawled
            batch = []
            while frontier and len(batch) < min(self.workers * 2, remaining):
                url, depth = frontier.pop(0)
                batch.append((url, depth))

            if not batch:
                break

            # fetch batch in parallel, write to DB sequentially
            # (SQLite doesn't handle concurrent writes)
            results = {}
            with ThreadPoolExecutor(max_workers=self.workers) as executor:
                future_map = {
                    executor.submit(self._fetch_url, url): (url, depth)
                    for url, depth in batch
                }
                for future in as_completed(future_map):
                    orig_url, depth = future_map[future]
                    try:
                        _, status_code, html = future.result()
                        results[orig_url] = (status_code, html, depth)
                    except Exception:
                        results[orig_url] = (None, None, depth)

            for url, (status_code, html, depth) in results.items():
                if html is None:
                    # Only store status_code if it's not None to avoid query issues
                    defaults = {'status': 'failed'}
                    if status_code is not None:
                        defaults['status_code'] = status_code
                    Page.objects.update_or_create(
                        project=self.project, url=url,
                        defaults=defaults
                    )
                    pages_crawled += 1
                    if on_page_saved:
                        on_page_saved(pages_crawled)
                    continue

                Page.objects.update_or_create(
                    project=self.project, url=url,
                    defaults={
                        'html_snapshot': html,
                        'status': 'crawled',
                        'status_code': status_code,
                        'crawled_at': timezone.now(),
                    }
                )
                pages_crawled += 1
                if on_page_saved:
                    on_page_saved(pages_crawled)

                if depth < self.max_depth and html:
                    for link in self.get_links(html, url):
                        with self.visited_lock:
                            if link not in self.visited:
                                self.visited.add(link)
                                frontier.append((link, depth + 1))
