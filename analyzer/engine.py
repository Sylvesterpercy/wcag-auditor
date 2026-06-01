import re
import logging
from bs4 import BeautifulSoup
from .models import Rule, Issue, PageResult

# Playwright for browser automation
try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

logger = logging.getLogger(__name__)


LEVEL_MAP = {
    'A':   ['A'],
    'AA':  ['A', 'AA'],
    'AAA': ['A', 'AA', 'AAA'],
}


def _truncate_html(html_str, max_length=200):
    """Helper function to truncate HTML strings consistently"""
    if len(html_str) <= max_length:
        return html_str
    return html_str[:max_length] + '...'


class AnalyzerEngine:

    def __init__(self, page, wcag_level):
        self.page = page
        self.wcag_level = wcag_level
        self.soup = BeautifulSoup(page.html_snapshot, 'lxml')

    def run(self):
        # Use bulk delete with queryset for efficiency instead of delete-then-recreate
        Issue.objects.filter(page=self.page).delete()

        applicable_levels = LEVEL_MAP.get(self.wcag_level, ['A'])
        rules = Rule.objects.filter(
            level__in=applicable_levels,
            is_active=True,
            check_type__in=['deterministic', 'heuristic']
        )

        # Collect issues and bulk create instead of individual creates
        issues_to_create = []
        for rule in rules:
            checker = CHECKERS.get(rule.wcag_id)
            if not checker:
                continue
            for issue in checker(self.soup):
                issues_to_create.append(Issue(
                    page=self.page,
                    rule=rule,
                    severity=issue['severity'],
                    message=issue['message'],
                    fix=rule.fix_suggestion,
                    element_snippet=issue.get('snippet', ''),
                    confidence=issue.get('confidence', 1.0),
                ))
        
        # Bulk create all issues at once (faster than individual creates)
        if issues_to_create:
            Issue.objects.bulk_create(issues_to_create, batch_size=100)

        self._save_result()

    def _save_result(self):
        counts = {'critical': 0, 'serious': 0, 'moderate': 0, 'minor': 0}
        for issue in self.page.issues.all():
            counts[issue.severity] += 1

        total = sum(counts.values())

        if total == 0:
            status = 'pass'
        elif counts['critical'] > 0 or counts['serious'] > 0:
            status = 'fail'
        elif counts['moderate'] > 0 or counts['minor'] > 0:
            status = 'partial'
        else:
            status = 'pass'

        PageResult.objects.update_or_create(
            page=self.page,
            defaults={
                'compliance_status': status,
                'total_issues': total,
                'critical_count': counts['critical'],
                'serious_count': counts['serious'],
                'moderate_count': counts['moderate'],
                'minor_count': counts['minor'],
            }
        )


def check_alt_text(soup):
    issues = []
    for img in soup.find_all('img'):
        if img.get('alt') is None:
            issues.append({
                'severity': 'critical',
                'message': 'Image is missing an alt attribute.',
                'snippet': str(img)[:200],
            })
    return issues


def check_input_labels(soup):
    issues = []
    skip_types = ('hidden', 'submit', 'button', 'reset', 'image')
    for inp in soup.find_all(['input', 'select', 'textarea']):
        if inp.get('type', '').lower() in skip_types:
            continue
        inp_id = inp.get('id')
        has_label = (
            (inp_id and soup.find('label', attrs={'for': inp_id}))
            or inp.get('aria-label')
            or inp.get('aria-labelledby')
            or inp.get('title')
        )
        if not has_label:
            issues.append({
                'severity': 'serious',
                'message': 'Form input is missing an accessible label.',
                'snippet': str(inp)[:200],
            })
    return issues


def check_heading_order(soup):
    issues = []
    prev = 0
    for h in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6']):
        level = int(h.name[1])
        if prev != 0 and level > prev + 1:
            issues.append({
                'severity': 'moderate',
                'message': f'Heading jumps from h{prev} to h{level}, skipping a level.',
                'snippet': str(h)[:200],
            })
        prev = level
    return issues


def check_lang_attribute(soup):
    issues = []
    html_tag = soup.find('html')
    if html_tag and not html_tag.get('lang'):
        issues.append({
            'severity': 'serious',
            'message': 'The <html> element is missing a lang attribute.',
            'snippet': str(html_tag)[:100],
        })
    return issues


def check_page_title(soup):
    issues = []
    title = soup.find('title')
    if not title or not title.get_text(strip=True):
        issues.append({
            'severity': 'serious',
            'message': 'Page is missing a descriptive <title> element.',
            'snippet': '',
        })
    return issues


def check_link_text(soup):
    vague = {'click here', 'here', 'read more', 'more', 'link', 'this', 'learn more'}
    issues = []
    for a in soup.find_all('a', href=True):
        text = a.get_text(strip=True).lower()
        if text in vague:
            issues.append({
                'severity': 'moderate',
                'message': f'Link text "{text}" does not describe its destination.',
                'snippet': str(a)[:200],
                'confidence': 0.9,
            })
    return issues


def check_skip_link(soup):
    anchors = soup.find_all('a', href=True)
    has_skip = any(
        '#' in a.get('href', '') and 'skip' in a.get_text(strip=True).lower()
        for a in anchors
    )
    if not has_skip:
        return [{'severity': 'moderate', 'message': 'No skip navigation link found on this page.', 'snippet': ''}]
    return []


def _parse_color(color_str):
    color_str = color_str.strip().lower()
    if color_str.startswith('rgb'):
        parts = color_str.replace('rgb(', '').replace(')', '').split(',')
        try:
            return tuple(int(p.strip()) for p in parts[:3])
        except ValueError:
            return None
    if color_str.startswith('#'):
        hex_val = color_str[1:]
        if len(hex_val) == 3:
            hex_val = ''.join(c * 2 for c in hex_val)
        if len(hex_val) == 6:
            try:
                return (int(hex_val[0:2], 16), int(hex_val[2:4], 16), int(hex_val[4:6], 16))
            except ValueError:
                return None
    return None


def _relative_luminance(rgb):
    result = []
    for channel in rgb:
        c = channel / 255.0
        result.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = result
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(rgb1, rgb2):
    l1, l2 = _relative_luminance(rgb1), _relative_luminance(rgb2)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def check_color_contrast(soup):
    # only checks elements with inline color + background-color styles
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '')
        text = tag.get_text(strip=True)
        if not text:
            continue

        color = bg_color = None
        for part in style.split(';'):
            part = part.strip()
            if part.startswith('color:'):
                color = part.split(':', 1)[1].strip()
            elif part.startswith('background-color:'):
                bg_color = part.split(':', 1)[1].strip()

        if not color or not bg_color:
            continue

        rgb_text = _parse_color(color)
        rgb_bg = _parse_color(bg_color)
        if not rgb_text or not rgb_bg:
            continue

        ratio = _contrast_ratio(rgb_text, rgb_bg)
        if ratio < 4.5:
            issues.append({
                'severity': 'serious',
                'message': f'Color contrast ratio is {ratio:.2f}:1, below the required 4.5:1. Text: "{text[:50]}"',
                'snippet': str(tag)[:200],
                'confidence': 1.0,
            })
    return issues


def check_keyboard_access(soup):
    issues = []
    for tag in soup.find_all(attrs={'onclick': True}):
        if tag.name not in ('a', 'button', 'input', 'textarea', 'select', 'option', 'label') and tag.get('role') not in ('button', 'link'):
            issues.append({
                'severity': 'serious',
                'message': 'Interactive element uses a mouse click handler but may not be keyboard operable.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_error_identification(soup):
    issues = []
    for inp in soup.find_all(['input', 'select', 'textarea']):
        if inp.get('aria-invalid', '').lower() == 'true' and not inp.get('aria-describedby'):
            issues.append({
                'severity': 'moderate',
                'message': 'Field is marked invalid but has no associated error description via aria-describedby.',
                'snippet': str(inp)[:200],
            })
    return issues


def check_parsing(soup):
    issues = []
    if not soup.find('html') or not soup.find('body'):
        issues.append({
            'severity': 'critical',
            'message': 'Document structure appears malformed or missing root <html> / <body> elements.',
            'snippet': str(soup)[:200],
        })
    return issues


def check_resize_text(soup):
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '').lower()
        if 'font-size:' in style and ('px' in style or 'pt' in style):
            issues.append({
                'severity': 'moderate',
                'message': 'Text uses fixed font sizes, which may prevent resizing up to 200% without loss of content.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_headings_labels(soup):
    # 2.4.6 — Check for empty headings
    issues = check_empty_headings(soup)
    # Also check form labels for this combined rule
    issues.extend(check_form_labels(soup))
    return issues


def check_empty_headings(soup):
    """Check if headings have descriptive text (part of 2.4.6)"""
    issues = []
    for heading in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6']):
        if not heading.get_text(strip=True):
            issues.append({
                'severity': 'moderate',
                'message': 'Heading element is empty or missing descriptive text.',
                'snippet': str(heading)[:200],
            })
    return issues


def check_form_labels(soup):
    """Check if form fields have accessible labels (part of 2.4.6)"""
    issues = []
    for inp in soup.find_all(['input', 'select', 'textarea']):
        if inp.get('type', '').lower() in ('hidden', 'submit', 'button', 'reset', 'image'):
            continue
        inp_id = inp.get('id')
        has_label = (
            (inp_id and soup.find('label', attrs={'for': inp_id}))
            or inp.get('aria-label')
            or inp.get('aria-labelledby')
            or inp.get('title')
            or inp.get('placeholder')
        )
        if not has_label:
            issues.append({
                'severity': 'moderate',
                'message': 'Form field is missing a descriptive label or accessible name.',
                'snippet': str(inp)[:200],
            })
    return issues


def check_consistent_navigation(soup):
    issues = []
    navs = soup.find_all('nav')
    if len(navs) > 1:
        nav_texts = [tuple(a.get_text(strip=True).lower() for a in nav.find_all('a')) for nav in navs]
        if len(set(nav_texts)) > 1:
            issues.append({
                'severity': 'minor',
                'message': 'Navigation menus vary across the page, which may reduce predictability.',
                'snippet': str(navs[0])[:200],
            })
    return issues


def check_contrast_enhanced(soup):
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '')
        text = tag.get_text(strip=True)
        if not text:
            continue

        color = bg_color = None
        for part in style.split(';'):
            part = part.strip()
            if part.startswith('color:'):
                color = part.split(':', 1)[1].strip()
            elif part.startswith('background-color:'):
                bg_color = part.split(':', 1)[1].strip()

        if not color or not bg_color:
            continue

        rgb_text = _parse_color(color)
        rgb_bg = _parse_color(bg_color)
        if not rgb_text or not rgb_bg:
            continue

        ratio = _contrast_ratio(rgb_text, rgb_bg)
        if ratio < 7:
            issues.append({
                'severity': 'serious',
                'message': f'Color contrast ratio is {ratio:.2f}:1, below the enhanced 7:1 requirement.',
                'snippet': str(tag)[:200],
                'confidence': 1.0,
            })
    return issues


def check_meaningful_sequence(soup):
    issues = []
    first_heading = soup.find(['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
    first_text = soup.find(['p', 'li', 'section', 'article', 'nav'])
    if first_heading and first_text and first_heading.name not in ('h1', 'h2') and first_heading.find_previous_sibling() is None:
        issues.append({
            'severity': 'minor',
            'message': 'Page content may not start with a meaningful sequence of headings and text.',
            'snippet': str(first_heading)[:200],
        })
    return issues


def check_sensory_characteristics(soup):
    issues = []
    suspicious = ('click the red', 'red button', 'green button', 'blue link', 'yellow box', 'shape', 'size', 'location')
    text = ' '.join(t.lower() for t in soup.stripped_strings)
    if any(pattern in text for pattern in suspicious):
        issues.append({
            'severity': 'moderate',
            'message': 'Content may rely on sensory characteristics such as color, shape, or location to convey instructions.',
            'snippet': text[:200],
            'confidence': 0.7,
        })
    return issues


def check_use_of_color(soup):
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '').lower()
        text = tag.get_text(strip=True).lower()
        if any(word in text for word in ('red', 'green', 'blue', 'yellow')) and 'color:' in style and not tag.get('aria-label'):
            issues.append({
                'severity': 'moderate',
                'message': 'Information appears to be conveyed by color alone without an accessible text label.',
                'snippet': str(tag)[:200],
                'confidence': 0.8,
            })
    return issues


def check_no_keyboard_trap(soup):
    issues = []
    for tag in soup.find_all(attrs={'onfocus': True}):
        issues.append({
            'severity': 'moderate',
            'message': 'Focusable element uses focus handling that may cause a keyboard trap.',
            'snippet': str(tag)[:200],
        })
    return issues


def check_timing_adjustable(soup):
    issues = []
    if soup.find('meta', attrs={'http-equiv': lambda v: v and v.lower() == 'refresh'}):
        issues.append({
            'severity': 'moderate',
            'message': 'Page uses a timed refresh or redirect. Provide a user control to disable or adjust time limits.',
            'snippet': 'meta http-equiv="refresh"',
        })
    for script in soup.find_all('script'):
        content = script.string or ''
        if 'setTimeout' in content or 'setInterval' in content:
            issues.append({
                'severity': 'moderate',
                'message': 'Page uses scripted timing. Ensure users can extend or turn off time limits.',
                'snippet': (content or '')[:200],
            })
    return issues


def check_three_flashes(soup):
    issues = []
    if soup.find('blink') or soup.find('marquee'):
        issues.append({
            'severity': 'serious',
            'message': 'Flashing content detected, which may cause seizure or distraction.',
            'snippet': 'blink/marquee element present',
        })
    for tag in soup.find_all(style=True):
        style = tag.get('style', '').lower()
        if 'animation:' in style or 'blink' in style:
            issues.append({
                'severity': 'serious',
                'message': 'Potential flashing animation detected. Ensure content does not flash more than three times per second.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_on_focus(soup):
    issues = []
    for tag in soup.find_all(attrs={'onfocus': True}):
        issues.append({
            'severity': 'moderate',
            'message': 'Element uses focus-driven behavior, which may change context unexpectedly.',
            'snippet': str(tag)[:200],
        })
    return issues


def check_on_input(soup):
    issues = []
    for tag in soup.find_all(['input', 'select', 'textarea']):
        if tag.get('onchange'):
            issues.append({
                'severity': 'moderate',
                'message': 'Input changes may trigger a context change automatically. Avoid auto-submitting or changing context on input.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_consistent_identification(soup):
    issues = []
    role_map = {}
    for tag in soup.find_all(['button', 'a', 'input']):
        role = tag.get('role') or tag.name
        text = tag.get_text(strip=True)
        if role and text:
            if role in role_map and role_map[role] != text:
                issues.append({
                    'severity': 'minor',
                    'message': 'Elements with the same role use inconsistent labels, which can confuse users.',
                    'snippet': str(tag)[:200],
                })
                break
            role_map[role] = text
    return issues


def check_motion_actuation(soup):
    issues = []
    if soup.find(attrs={'ontouchstart': True}) or soup.find(attrs={'ondevicemotion': True}) or soup.find(attrs={'onorientationchange': True}):
        issues.append({
            'severity': 'moderate',
            'message': 'Motion-actuated functionality detected. Provide a non-motion UI alternative and allow motion to be disabled.',
            'snippet': 'motion event handler present',
        })
    for script in soup.find_all('script'):
        content = script.string or ''
        if 'devicemotion' in content or 'deviceorientation' in content:
            issues.append({
                'severity': 'moderate',
                'message': 'Scripted motion input detected. Ensure there is a UI alternative.',
                'snippet': (content or '')[:200],
            })
    return issues


def check_audio_video(soup):
    issues = []
    for tag in soup.find_all(['audio', 'video']):
        if not tag.find('track'):
            issues.append({
                'severity': 'serious',
                'message': f'Media element missing text alternative or track element: {str(tag)[:100]}',
                'snippet': str(tag)[:200],
            })
    return issues


def check_video_captions(soup):
    issues = []
    for video in soup.find_all('video'):
        if not video.find('track', attrs={'kind': 'captions'}):
            issues.append({
                'severity': 'serious',
                'message': 'Video element is missing a captions track.',
                'snippet': str(video)[:200],
            })
    return issues


def check_audio_control(soup):
    issues = []
    for audio in soup.find_all('audio'):
        if audio.get('autoplay') is not None and not audio.get('controls'):
            issues.append({
                'severity': 'serious',
                'message': 'Audio element auto-plays without providing user controls.',
                'snippet': str(audio)[:200],
            })
    return issues


def check_pause_stop(soup):
    issues = []
    for tag in soup.find_all(['marquee', 'blink']):
        issues.append({
            'severity': 'serious',
            'message': f'<{tag.name}> element causes moving content with no pause control.',
            'snippet': str(tag)[:200],
        })
    return issues


def check_focus_order(soup):
    positive_tabindex = []
    for tag in soup.find_all(tabindex=True):
        try:
            val = int(tag.get('tabindex'))
            if val > 0:
                positive_tabindex.append((val, tag))
        except ValueError:
            pass
    if positive_tabindex:
        return [{
            'severity': 'moderate',
            'message': f'Found {len(positive_tabindex)} element(s) with positive tabindex values which can disrupt natural focus order.',
            'snippet': str(positive_tabindex[0][1])[:200],
        }]
    return []


def check_label_in_name(soup):
    issues = []
    for tag in soup.find_all(attrs={'aria-label': True}):
        visible_text = tag.get_text(strip=True).lower()
        aria_label = tag.get('aria-label', '').lower()
        if visible_text and aria_label and visible_text not in aria_label:
            issues.append({
                'severity': 'moderate',
                'message': f'aria-label "{aria_label}" does not contain the visible text "{visible_text}".',
                'snippet': str(tag)[:200],
            })
    return issues


def check_labels_instructions(soup):
    issues = []
    skip_types = ('hidden', 'submit', 'button', 'reset', 'image')
    for inp in soup.find_all(['input', 'select', 'textarea']):
        if inp.get('type', '').lower() in skip_types:
            continue
        inp_id = inp.get('id')
        has_label = (
            (inp_id and soup.find('label', attrs={'for': inp_id}))
            or inp.get('aria-label')
            or inp.get('aria-labelledby')
            or inp.get('placeholder')
            or inp.get('title')
        )
        if not has_label:
            issues.append({
                'severity': 'moderate',
                'message': 'Form field has no visible label or placeholder instruction.',
                'snippet': str(inp)[:200],
            })
    return issues


def check_reflow(soup):    # 1.4.10 — check for fixed-width containers that would break at 320px
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '').lower()
        for part in style.split(';'):
            part = part.strip()
            if part.startswith('width:') and 'px' in part:
                try:
                    val = int(''.join(filter(str.isdigit, part.split(':')[1])))
                    if val > 320:
                        issues.append({
                            'severity': 'moderate',
                            'message': f'Fixed width of {val}px may cause horizontal scrolling at 320px viewport.',
                            'snippet': str(tag)[:200],
                        })
                        break
                except (ValueError, IndexError):
                    pass
    return issues


def check_non_text_contrast(soup):
    # 1.4.11 — buttons and inputs should have visible borders or backgrounds
    issues = []
    for tag in soup.find_all(['button', 'input', 'select', 'textarea']):
        style = tag.get('style', '').lower()
        if 'border:none' in style.replace(' ', '') or 'border:0' in style.replace(' ', ''):
            issues.append({
                'severity': 'serious',
                'message': f'<{tag.name}> has no border — may not meet 3:1 non-text contrast requirement.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_text_spacing(soup):
    # 1.4.12 — fixed line-height on text containers can break text spacing
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '').lower()
        for part in style.split(';'):
            part = part.strip()
            if part.startswith('line-height:') and 'px' in part:
                issues.append({
                    'severity': 'moderate',
                    'message': 'Fixed pixel line-height may prevent users from adjusting text spacing.',
                    'snippet': str(tag)[:200],
                })
                break
    return issues


def check_focus_visible(soup):
    # 2.4.7 — outline:none on focusable elements removes visible focus indicator
    issues = []
    focusable = soup.find_all(['a', 'button', 'input', 'select', 'textarea'])
    for tag in focusable:
        style = tag.get('style', '').lower().replace(' ', '')
        if 'outline:none' in style or 'outline:0' in style:
            issues.append({
                'severity': 'serious',
                'message': f'<{tag.name}> has outline removed — keyboard focus will not be visible.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_pointer_gestures(soup):
    # 2.5.1 — elements with touch event handlers should have click alternatives
    issues = []
    for tag in soup.find_all(attrs={'ontouchstart': True}):
        if not tag.get('onclick') and not tag.get('href'):
            issues.append({
                'severity': 'moderate',
                'message': 'Element uses touch gesture without a single-pointer (click) alternative.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_error_suggestion(soup):
    # 3.3.3 — inputs with required attribute should have associated error message containers
    issues = []
    for inp in soup.find_all(['input', 'select', 'textarea'], attrs={'required': True}):
        inp_id = inp.get('id', '')
        has_error_ref = inp.get('aria-describedby') or inp.get('aria-errormessage')
        if not has_error_ref and inp_id:
            # check if there's an element that references this input for errors
            error_el = soup.find(attrs={'id': f'{inp_id}-error'}) or soup.find(attrs={'id': f'error-{inp_id}'})
            if not error_el:
                issues.append({
                    'severity': 'moderate',
                    'message': f'Required field has no associated error message element (aria-describedby missing).',
                    'snippet': str(inp)[:200],
                })
    return issues


def check_error_prevention(soup):
    # 3.3.4 — forms with financial/legal keywords should have confirmation patterns
    issues = []
    forms = soup.find_all('form')
    sensitive_keywords = {'payment', 'checkout', 'purchase', 'subscribe', 'confirm', 'delete', 'submit'}
    for form in forms:
        form_text = form.get_text(strip=True).lower()
        if any(kw in form_text for kw in sensitive_keywords):
            # check for confirmation checkbox or review step indicators
            has_confirm = (
                form.find('input', attrs={'type': 'checkbox'})
                or form.find(string=lambda t: t and any(w in t.lower() for w in ['confirm', 'review', 'agree']))
            )
            if not has_confirm:
                issues.append({
                    'severity': 'moderate',
                    'message': 'Form appears to handle sensitive data but has no confirmation or review step.',
                    'snippet': str(form)[:200],
                })
    return issues


def check_audio_description(soup):
    issues = []
    for video in soup.find_all('video'):
        desc_track = video.find('track', attrs={'kind': 'descriptions'})
        if not desc_track:
            issues.append({
                'severity': 'moderate',
                'message': 'Video element is missing an audio description track (kind="descriptions").',
                'snippet': str(video)[:200],
            })
    return issues


# 1.2.5 uses same logic as 1.2.3
check_audio_description_prerecorded = check_audio_description


def check_orientation(soup):
    issues = []
    for tag in soup.find_all(style=True):
        style = tag.get('style', '').lower().replace(' ', '')
        if 'transform:rotate(90' in style or 'transform:rotate(-90' in style or 'transform:rotate(270' in style:
            issues.append({
                'severity': 'moderate',
                'message': 'Element uses CSS rotation that may lock content to a single display orientation.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_input_purpose(soup):
    personal_keywords = {
        'name', 'email', 'tel', 'phone', 'address', 'zip',
        'postcode', 'postal', 'city', 'country', 'password', 'username',
    }
    issues = []
    for inp in soup.find_all('input'):
        if inp.get('autocomplete'):
            continue
        combined = (inp.get('name', '') + inp.get('id', '') + inp.get('placeholder', '')).lower()
        if any(kw in combined for kw in personal_keywords):
            issues.append({
                'severity': 'moderate',
                'message': 'Input field appears to collect personal data but is missing an autocomplete attribute.',
                'snippet': str(inp)[:200],
            })
    return issues


def check_multiple_ways(soup):
    has_search = bool(
        soup.find('input', attrs={'type': 'search'}) or
        soup.find('form', attrs={'role': 'search'}) or
        soup.find(attrs={'aria-label': lambda v: v and 'search' in v.lower()}) or
        soup.find('a', string=lambda t: t and 'sitemap' in t.lower())
    )
    if not has_search:
        return [{
            'severity': 'minor',
            'message': 'No search functionality or sitemap link found. Provide multiple ways to find content.',
            'snippet': '',
        }]
    return []


def check_language_of_parts(soup):
    issues = []
    for tag in soup.find_all(attrs={'xml:lang': True}):
        if not tag.get('lang'):
            issues.append({
                'severity': 'minor',
                'message': 'Element uses xml:lang but is missing the lang attribute.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_status_messages(soup):
    issues = []
    status_patterns = ['alert', 'error', 'success', 'warning', 'notification', 'message', 'toast']
    for tag in soup.find_all(['div', 'span', 'p', 'section']):
        if tag.get('role') in ('status', 'alert', 'log', 'marquee', 'timer'):
            continue
        if tag.get('aria-live'):
            continue
        combined = ' '.join(tag.get('class', [])).lower() + ' ' + tag.get('id', '').lower()
        if any(p in combined for p in status_patterns):
            issues.append({
                'severity': 'moderate',
                'message': 'Element appears to be a status message container but is missing role="status" or aria-live.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_pointer_cancellation(soup):
    issues = []
    for tag in soup.find_all(attrs={'onmousedown': True}):
        if not tag.get('onmouseup') and not tag.get('onclick'):
            issues.append({
                'severity': 'moderate',
                'message': 'Element uses onmousedown without onmouseup — actions should trigger on up-event to allow cancellation.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_character_key_shortcuts(soup):
    issues = []
    for tag in soup.find_all(attrs={'accesskey': True}):
        key = tag.get('accesskey', '').strip()
        if len(key) == 1:
            issues.append({
                'severity': 'moderate',
                'message': f'Element uses accesskey="{key}" — single-character shortcuts must be remappable or disableable.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_location(soup):
    # 2.4.8 — page should have breadcrumb or location indicator
    has_breadcrumb = bool(
        soup.find(attrs={'aria-label': lambda v: v and 'breadcrumb' in v.lower()}) or
        soup.find('nav', attrs={'aria-label': lambda v: v and 'breadcrumb' in v.lower()}) or
        soup.find(attrs={'class': lambda c: c and any('breadcrumb' in cls.lower() for cls in c)})
    )
    if not has_breadcrumb:
        return [{
            'severity': 'minor',
            'message': 'No breadcrumb navigation found. Add a breadcrumb with aria-label="breadcrumb" to show users their location.',
            'snippet': '',
        }]
    return []


def check_link_purpose_only(soup):
    # 2.4.9 — stricter than 2.4.4, link text must work without any context
    vague = {'click here', 'here', 'read more', 'more', 'link', 'this', 'learn more',
             'details', 'info', 'information', 'continue', 'go', 'view', 'see more'}
    issues = []
    for a in soup.find_all('a', href=True):
        text = a.get_text(strip=True).lower()
        aria = a.get('aria-label', '').strip()
        if not aria and text in vague:
            issues.append({
                'severity': 'moderate',
                'message': f'Link text "{text}" does not describe its destination when read in isolation.',
                'snippet': str(a)[:200],
                'confidence': 0.9,
            })
    return issues


def check_section_headings(soup):
    # 2.4.10 — page should have at least one h1 and use headings to structure content
    issues = []
    h1_tags = soup.find_all('h1')
    if not h1_tags:
        issues.append({
            'severity': 'moderate',
            'message': 'Page has no h1 element. Add a main heading to identify the primary topic.',
            'snippet': '',
        })
    all_headings = soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
    if len(all_headings) < 2:
        issues.append({
            'severity': 'minor',
            'message': 'Page has fewer than 2 headings. Use headings to organize content into sections.',
            'snippet': '',
        })
    return issues


def check_reading_level(soup):
    # 3.1.5 — estimate reading level using Flesch-Kincaid approximation
    text = soup.get_text(separator=' ', strip=True)
    sentences = [s.strip() for s in re.split(r'[.!?]+', text) if len(s.strip()) > 10]
    words = re.findall(r'\b[a-zA-Z]+\b', text)
    if not sentences or not words:
        return []
    avg_sentence_length = len(words) / len(sentences)
    # approximate syllable count: count vowel groups
    syllables = sum(max(1, len(re.findall(r'[aeiouAEIOU]+', w))) for w in words)
    avg_syllables = syllables / len(words)
    # Flesch-Kincaid Grade Level
    fk_grade = 0.39 * avg_sentence_length + 11.8 * avg_syllables - 15.59
    # Handle NaN or infinity
    if not isinstance(fk_grade, (int, float)) or fk_grade != fk_grade:  # NaN check
        logger.warning('Could not calculate reading level (NaN result)')
        return []
    # Cap extremely high values (prevents infinity)
    fk_grade = min(fk_grade, 18.0)  # Cap at college level
    if fk_grade > 8:
        return [{
            'severity': 'minor',
            'message': f'Estimated reading level is grade {fk_grade:.1f} (Flesch-Kincaid). Aim for grade 8 or below for broad accessibility.',
            'snippet': '',
            'confidence': 0.7,
        }]
    return []


def check_hover_focus_content(soup):
    # 1.4.13 — elements with title or data-tooltip should also have aria-describedby
    issues = []
    for tag in soup.find_all(attrs={'title': True}):
        if tag.name in ('html', 'head', 'body', 'meta', 'link', 'script', 'style'):
            continue
        title = tag.get('title', '').strip()
        if title and not tag.get('aria-describedby') and not tag.get('aria-label'):
            issues.append({
                'severity': 'minor',
                'message': 'Element uses title attribute for tooltip content but lacks aria-describedby — tooltip may not be accessible to keyboard users.',
                'snippet': str(tag)[:200],
            })
    return issues


def check_abbreviations(soup):
    # 3.1.4 — common abbreviations should be wrapped in <abbr title="...">
    common_abbrs = {
        'HTML', 'CSS', 'JS', 'API', 'URL', 'HTTP', 'HTTPS', 'WCAG', 'ADA',
        'UI', 'UX', 'CMS', 'SEO', 'FAQ', 'PDF', 'XML', 'JSON', 'SQL', 'AI',
        'ML', 'NLP', 'SDK', 'IDE', 'CDN', 'DNS', 'IP', 'SSL', 'TLS', 'ARIA',
    }
    issues = []
    text_nodes = soup.find_all(string=True)
    found = set()
    for node in text_nodes:
        parent = node.parent
        if parent and parent.name == 'abbr':
            continue
        matches = re.findall(r'\b([A-Z]{2,})\b', str(node))
        for match in matches:
            if match in common_abbrs and match not in found:
                found.add(match)
                issues.append({
                    'severity': 'minor',
                    'message': f'Abbreviation "{match}" found without an <abbr title="..."> element.',
                    'snippet': match,
                    'confidence': 0.8,
                })
    return issues


def check_help(soup):
    # 3.3.5 — context-sensitive help is available for user input
    issues = []
    form_fields = soup.find_all(['input', 'textarea', 'select'])
    for field in form_fields:
        field_id = field.get('id', '')
        field_name = field.get('name', '')
        
        # Check if field has aria-describedby pointing to help text
        has_aria_describedby = field.get('aria-describedby', '')
        
        # Check for associated help text or aria-label
        has_help_text = False
        if has_aria_describedby:
            help_elem = soup.find(id=has_aria_describedby)
            if help_elem and help_elem.get_text(strip=True):
                has_help_text = True
        
        # Check for placeholder hint
        if field.get('placeholder', ''):
            has_help_text = True
        
        # Check for adjacent label or help text
        parent = field.parent
        while parent and parent.name in ['div', 'fieldset']:
            label = parent.find('label')
            small = parent.find('small')
            if label and label.get_text(strip=True):
                has_help_text = True
                break
            if small and small.get_text(strip=True):
                help_text = small.get_text(strip=True)
                if help_text and len(help_text) > 10:
                    has_help_text = True
                    break
            parent = parent.parent
        
        if not has_help_text and field_id:
            issues.append({
                'severity': 'minor',
                'message': f'Form field (id: {field_id}) lacks context-sensitive help or instructions.',
                'snippet': str(field),
                'confidence': 0.7,
            })
    return issues


def check_animation_from_interactions(soup):
    # 2.3.3 — motion animation triggered by interaction can be disabled
    issues = []
    
    # Check for CSS animations triggered by user interactions
    style_tags = soup.find_all('style')
    css_text = ''
    for tag in style_tags:
        css_text += tag.get_text()
    
    # Look for animation triggers that might not respect prefers-reduced-motion
    import re
    animations = re.findall(r'(@keyframes\s+\w+|animation\s*:|transition\s*:)', css_text)
    
    if animations and 'prefers-reduced-motion' not in css_text:
        issues.append({
            'severity': 'minor',
            'message': 'Animations detected but no prefers-reduced-motion support found.',
            'snippet': 'CSS animations present',
            'confidence': 0.6,
        })
    
    # Check for JavaScript event handlers that might trigger animations
    interactive_elements = soup.find_all(['button', 'a', '[onclick]'])
    for elem in interactive_elements:
        if elem.get('onclick') or elem.get('onhover') or elem.get('onfocus'):
            # This is a heuristic check - would need JS analysis for certainty
            pass
    
    return issues


def check_target_size_enhanced(soup):
    # 2.5.5 — interactive elements should be at least 44x44 CSS pixels
    issues = []
    
    # Check for elements with small dimensions
    interactive = soup.find_all(['button', 'a', 'input', 'select', 'textarea'])
    
    for elem in interactive:
        # Get inline style
        style = elem.get('style', '')
        
        # Parse width and height from style
        import re
        width_match = re.search(r'width\s*:\s*(\d+(?:px|%|em|rem)?)', style)
        height_match = re.search(r'height\s*:\s*(\d+(?:px|%|em|rem)?)', style)
        
        width = width_match.group(1) if width_match else None
        height = height_match.group(1) if height_match else None
        
        # Heuristic: if both width and height are specified and look small
        if width and height and 'px' in str(width) and 'px' in str(height):
            try:
                w_val = int(re.search(r'\d+', str(width)).group())
                h_val = int(re.search(r'\d+', str(height)).group())
                if w_val < 44 or h_val < 44:
                    issues.append({
                        'severity': 'minor',
                        'message': f'Interactive element ({elem.name}) has dimensions {w_val}x{h_val}px, below 44x44 recommended minimum.',
                        'snippet': str(elem)[:100],
                        'confidence': 0.7,
                    })
            except (ValueError, AttributeError):
                pass
    
    return issues


def check_visual_presentation(soup):
    # 1.4.8 — visual presentation should follow spacing and alignment guidelines
    issues = []
    
    # Check CSS for proper line-height, word-spacing, letter-spacing
    style_tags = soup.find_all('style')
    css_text = ''
    for tag in style_tags:
        css_text += tag.get_text()
    
    import re
    
    # Check if line-height is set to at least 1.5
    has_good_line_height = re.search(r'line-height\s*:\s*(?:[0-9]*\.?[0-9]+(?:\s*!important)?|1\.[5-9]|[2-9])', css_text)
    
    # Check if text-align doesn't use justify (or if it does, warn)
    has_justify = re.search(r'text-align\s*:\s*justify', css_text)
    
    if not has_good_line_height:
        issues.append({
            'severity': 'minor',
            'message': 'Line height of at least 1.5 not explicitly set in CSS.',
            'snippet': 'Missing line-height: 1.5 or greater',
            'confidence': 0.6,
        })
    
    if has_justify:
        issues.append({
            'severity': 'minor',
            'message': 'Text is justified (text-align: justify), which can reduce readability for some users.',
            'snippet': 'text-align: justify',
            'confidence': 0.7,
        })
    
    return issues


def check_keyboard_no_exception(soup, page=None):
    # 2.1.3 — all functionality must be keyboard operable with no exceptions
    # This requires browser automation to test actual keyboard navigation
    import re
    issues = []
    
    if page and PLAYWRIGHT_AVAILABLE:
        # Browser automation check using Playwright
        try:
            # Get all interactive elements
            interactive_selectors = [
                'button',
                'a[href]',
                'input:not([type="hidden"])',
                'select',
                'textarea',
                '[role="button"]',
                '[role="link"]',
                '[onclick]',
            ]
            
            for selector in interactive_selectors:
                try:
                    elements = page.query_selector_all(selector)
                    for elem in elements:
                        # Test if element is focusable via keyboard
                        is_focusable = page.evaluate('''
                            (elem) => {
                                const element = elem;
                                const tabindex = element.getAttribute('tabindex');
                                if (tabindex === '-1') return false;
                                if (element.getAttribute('disabled') !== null) return false;
                                if (element.getAttribute('aria-hidden') === 'true') return false;
                                return true;
                            }
                        ''', elem)
                        
                        if not is_focusable:
                            tag_name = page.evaluate('(elem) => elem.tagName', elem)
                            issues.append({
                                'severity': 'major',
                                'message': f'Interactive element ({tag_name}) is not keyboard focusable.',
                                'snippet': f'{tag_name}',
                                'confidence': 0.9,
                            })
                except Exception as e:
                    pass
        except Exception as e:
            # Fall back to static check if browser automation fails
            pass
    
    # Static HTML-based fallback checks
    interactive = soup.find_all(['button', 'a', 'input', 'select', 'textarea'])
    
    for elem in interactive:
        tabindex = elem.get('tabindex', '')
        has_onclick = elem.get('onclick', '')
        
        if has_onclick and elem.name not in ['button', 'a', 'input']:
            issues.append({
                'severity': 'major',
                'message': f'Non-interactive element ({elem.name}) has onclick handler but lacks semantic meaning.',
                'snippet': str(elem)[:100],
                'confidence': 0.8,
            })
        
        if tabindex and int(tabindex) < 0:
            issues.append({
                'severity': 'minor',
                'message': 'Element with tabindex="-1" is removed from keyboard navigation.',
                'snippet': str(elem)[:100],
                'confidence': 0.9,
            })
    
    return issues


def check_no_timing(soup, page=None):
    # 2.2.3 — timing should not be essential except for synchronized media or real-time events
    import re
    issues = []
    
    if page and PLAYWRIGHT_AVAILABLE:
        # Browser automation: detect actual timing constraints
        try:
            # Execute script to find timing constraints
            timing_data = page.evaluate('''
                () => {
                    const timings = [];
                    
                    // Check for page-level timeouts
                    if (window.__timeouts) {
                        timings.push('Page has setTimeout/setInterval handlers');
                    }
                    
                    // Check for session timeout
                    if (window.__sessionTimeout) {
                        timings.push('Session timeout detected');
                    }
                    
                    // Check for navigation timeouts
                    const links = document.querySelectorAll('a[onclick*="setTimeout"]');
                    if (links.length > 0) {
                        timings.push(`${links.length} links with setTimeout handlers`);
                    }
                    
                    return timings;
                }
            ''')
            
            for timing in timing_data:
                issues.append({
                    'severity': 'minor',
                    'message': f'Timing constraint detected: {timing}',
                    'snippet': timing,
                    'confidence': 0.8,
                })
        except Exception as e:
            pass
    
    # Static check for timeout patterns in scripts
    script_tags = soup.find_all('script')
    
    timeout_patterns = [
        r'setTimeout\s*\(',
        r'setInterval\s*\(',
        r'sessionStorage\..*timeout',
        r'inactivityTimeout|idleTimeout',
    ]
    
    found_timings = set()
    for script in script_tags:
        if script.string:
            for pattern in timeout_patterns:
                if re.search(pattern, script.string, re.IGNORECASE):
                    found_timings.add(pattern.replace(r'\s*', ' '))
    
    if found_timings:
        for timing in found_timings:
            issues.append({
                'severity': 'minor',
                'message': f'Timing constraint detected: {timing}. Verify timing is not essential to functionality.',
                'snippet': timing,
                'confidence': 0.6,
            })
    
    return issues


def check_interruptions(soup, page=None):
    # 2.2.4 — interruptions can be deferred or suppressed
    import re
    issues = []
    
    if page and PLAYWRIGHT_AVAILABLE:
        # Browser automation: detect actual modal/dialog behavior
        try:
            # Check for open modals/dialogs
            modals = page.query_selector_all('[role="dialog"], .modal, .popup, [aria-modal="true"]')
            
            for modal in modals:
                # Check if modal has close mechanism
                close_button = page.evaluate('''
                    (elem) => {
                        const btn = elem.querySelector('[aria-label*="close"], [aria-label*="dismiss"], .close, .dismiss');
                        return btn !== null;
                    }
                ''', modal)
                
                if not close_button:
                    issues.append({
                        'severity': 'minor',
                        'message': 'Modal dialog detected without visible close/dismiss mechanism.',
                        'snippet': 'Modal without close button',
                        'confidence': 0.8,
                    })
                
                # Check if modal is escapable via Escape key
                is_escapable = page.evaluate('''
                    (elem) => {
                        // This would require actually testing Escape key
                        // For now, check for aria-modal attribute
                        return elem.getAttribute('aria-modal') === 'true';
                    }
                ''', modal)
        except Exception as e:
            pass
    
    # Static check for modals without close options
    modals = soup.find_all(['div', 'dialog'], class_=re.compile(r'modal|popup|alert', re.IGNORECASE))
    
    for modal in modals:
        # Check if modal has a close button
        close_btn = modal.find(['button', 'a'], class_=re.compile(r'close|dismiss|cancel', re.IGNORECASE))
        close_text = modal.find(string=re.compile(r'close|dismiss|cancel', re.IGNORECASE))
        
        if not close_btn and not close_text:
            issues.append({
                'severity': 'minor',
                'message': 'Modal or popup detected without visible close/dismiss option.',
                'snippet': str(modal)[:100],
                'confidence': 0.7,
            })
    
    # Check for auto-opening alerts
    scripts = soup.find_all('script')
    for script in scripts:
        if script.string and re.search(r'alert\(|confirm\(|\.show\(\)|\.trigger\(', script.string):
            issues.append({
                'severity': 'minor',
                'message': 'Auto-triggering dialog or notification detected. Ensure user can suppress it.',
                'snippet': 'JavaScript alert/modal trigger',
                'confidence': 0.5,
            })
    
    return issues


def check_reauthentication(soup, page=None):
    # 2.2.5 — re-authentication should not cause data loss
    import re
    issues = []
    
    if page and PLAYWRIGHT_AVAILABLE:
        # Browser automation: test session handling
        try:
            # Check if page preserves form data
            form_data = page.evaluate('''
                () => {
                    const forms = document.querySelectorAll('form');
                    return {
                        formCount: forms.length,
                        inputCount: document.querySelectorAll('input, textarea, select').length,
                        hasStorage: {
                            session: !!sessionStorage.length,
                            local: !!localStorage.length,
                        }
                    };
                }
            ''')
            
            if form_data['formCount'] > 0:
                issues.append({
                    'severity': 'info',
                    'message': f'Form detected ({form_data["inputCount"]} inputs). Verify data persists across re-authentication.',
                    'snippet': f'{form_data["inputCount"]} form inputs found',
                    'confidence': 0.7,
                })
        except Exception as e:
            pass
    
    # Static checks
    login_forms = soup.find_all('form', class_=re.compile(r'login|auth|signin', re.IGNORECASE))
    
    if login_forms:
        issues.append({
            'severity': 'info',
            'message': 'Login/authentication form detected. Verify that re-authentication preserves form data.',
            'snippet': 'Login form found',
            'confidence': 0.5,
        })
    
    # Check for session/storage access
    scripts = soup.find_all('script')
    for script in scripts:
        if script.string and re.search(r'sessionStorage|localStorage|session.*data', script.string):
            issues.append({
                'severity': 'info',
                'message': 'Session/storage access detected. Ensure data is preserved across re-authentication.',
                'snippet': 'Session storage access',
                'confidence': 0.5,
            })
    
    return issues


def check_timeouts(soup, page=None):
    # 2.2.6 — user must be warned before session timeout
    import re
    issues = []
    
    if page and PLAYWRIGHT_AVAILABLE:
        # Browser automation: check for timeout UI elements
        try:
            timeout_ui = page.evaluate('''
                () => {
                    const elements = {
                        warnings: document.querySelectorAll('[aria-label*="timeout"], [aria-label*="expire"], [title*="timeout"]'),
                        countdowns: document.querySelectorAll('[class*="countdown"], [id*="timer"]'),
                        dialogs: document.querySelectorAll('[role="alertdialog"]'),
                    };
                    return {
                        hasWarning: elements.warnings.length > 0 || elements.countdowns.length > 0,
                        warningCount: elements.warnings.length,
                        countdownCount: elements.countdowns.length,
                        dialogCount: elements.dialogs.length,
                    };
                }
            ''')
            
            if not timeout_ui['hasWarning']:
                issues.append({
                    'severity': 'minor',
                    'message': 'No session timeout warning or countdown timer UI detected.',
                    'snippet': 'Missing timeout warning',
                    'confidence': 0.7,
                })
        except Exception as e:
            pass
    
    # Static checks
    script_tags = soup.find_all('script')
    timeout_warning_found = False
    
    warning_patterns = [
        r'Your session will expire in',
        r'Session timeout warning',
        r'sessionExpirationWarning',
        r'inactivity.*warning|warning.*inactivity',
        r'timeout.*warn|warn.*timeout',
    ]
    
    for script in script_tags:
        if script.string:
            for pattern in warning_patterns:
                if re.search(pattern, script.string, re.IGNORECASE):
                    timeout_warning_found = True
                    break
    
    # Check for countdown timer elements
    countdown_elements = soup.find_all(['div', 'span', 'p'], 
                                       string=re.compile(r'expires?|timeout|remaining.*\d+|minutes?|seconds?', re.IGNORECASE))
    
    if not timeout_warning_found and not countdown_elements:
        issues.append({
            'severity': 'minor',
            'message': 'No session timeout warning or countdown timer detected. Users should be warned of inactivity timeouts.',
            'snippet': 'Missing timeout warning',
            'confidence': 0.6,
        })
    
    return issues


CHECKERS = {
    '1.1.1': check_alt_text,
    '1.2.1': check_audio_video,
    '1.2.2': check_video_captions,
    '1.2.3': check_audio_description,
    '1.2.5': check_audio_description_prerecorded,
    '1.3.1': check_heading_order,
    '1.3.4': check_orientation,
    '1.3.5': check_input_purpose,
    '1.4.2': check_audio_control,
    '1.4.3': check_color_contrast,
    '1.4.10': check_reflow,
    '1.4.11': check_non_text_contrast,
    '1.4.12': check_text_spacing,
    '1.4.13': check_hover_focus_content,
    '2.1.4': check_character_key_shortcuts,
    '2.2.2': check_pause_stop,
    '2.4.1': check_skip_link,
    '2.4.2': check_page_title,
    '2.4.3': check_focus_order,
    '2.4.4': check_link_text,
    '2.4.5': check_multiple_ways,
    '2.4.6': check_headings_labels,
    '2.4.7': check_focus_visible,
    '2.4.8': check_location,
    '2.4.9': check_link_purpose_only,
    '2.4.10': check_section_headings,
    '2.5.1': check_pointer_gestures,
    '2.5.2': check_pointer_cancellation,
    '2.5.3': check_label_in_name,
    '2.5.4': check_motion_actuation,
    '3.1.1': check_lang_attribute,
    '3.1.2': check_language_of_parts,
    '3.1.4': check_abbreviations,
    '3.1.5': check_reading_level,
    '3.2.1': check_on_focus,
    '3.2.2': check_on_input,
    '3.2.3': check_consistent_navigation,
    '3.2.4': check_consistent_identification,
    '3.3.1': check_error_identification,
    '3.3.2': check_labels_instructions,
    '3.3.3': check_error_suggestion,
    '3.3.4': check_error_prevention,
    '4.1.1': check_parsing,
    '4.1.2': check_input_labels,
    '4.1.3': check_status_messages,
    '1.3.2': check_meaningful_sequence,
    '1.3.3': check_sensory_characteristics,
    '1.4.1': check_use_of_color,
    '1.4.4': check_resize_text,
    '1.4.6': check_contrast_enhanced,
    '2.1.1': check_keyboard_access,
    '2.1.2': check_no_keyboard_trap,
    '2.2.1': check_timing_adjustable,
    '2.3.1': check_three_flashes,
    '3.3.5': check_help,
    '2.3.3': check_animation_from_interactions,
    '2.5.5': check_target_size_enhanced,
    '1.4.8': check_visual_presentation,
    '2.1.3': check_keyboard_no_exception,
    '2.2.3': check_no_timing,
    '2.2.4': check_interruptions,
    '2.2.5': check_reauthentication,
    '2.2.6': check_timeouts,
}
