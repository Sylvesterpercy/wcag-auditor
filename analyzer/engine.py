from bs4 import BeautifulSoup
from .models import Rule, Issue, PageResult


LEVEL_MAP = {
    'A':   ['A'],
    'AA':  ['A', 'AA'],
    'AAA': ['A', 'AA', 'AAA'],
}


class AnalyzerEngine:

    def __init__(self, page, wcag_level):
        self.page = page
        self.wcag_level = wcag_level
        self.soup = BeautifulSoup(page.html_snapshot, 'lxml')

    def run(self):
        Issue.objects.filter(page=self.page).delete()

        applicable_levels = LEVEL_MAP.get(self.wcag_level, ['A'])
        rules = Rule.objects.filter(
            level__in=applicable_levels,
            is_active=True,
            check_type__in=['deterministic', 'heuristic']
        )

        for rule in rules:
            checker = CHECKERS.get(rule.wcag_id)
            if not checker:
                continue
            for issue in checker(self.soup):
                Issue.objects.create(
                    page=self.page,
                    rule=rule,
                    severity=issue['severity'],
                    message=issue['message'],
                    fix=rule.fix_suggestion,
                    element_snippet=issue.get('snippet', ''),
                    confidence=issue.get('confidence', 1.0),
                )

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


def check_reflow(soup):
    # 1.4.10 — check for fixed-width containers that would break at 320px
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


CHECKERS = {
    '1.1.1': check_alt_text,
    '1.2.1': check_audio_video,
    '1.2.2': check_video_captions,
    '1.3.1': check_heading_order,
    '1.4.2': check_audio_control,
    '1.4.3': check_color_contrast,
    '1.4.10': check_reflow,
    '1.4.11': check_non_text_contrast,
    '1.4.12': check_text_spacing,
    '2.2.2': check_pause_stop,
    '2.4.1': check_skip_link,
    '2.4.2': check_page_title,
    '2.4.3': check_focus_order,
    '2.4.4': check_link_text,
    '2.4.7': check_focus_visible,
    '2.5.1': check_pointer_gestures,
    '2.5.3': check_label_in_name,
    '3.1.1': check_lang_attribute,
    '3.3.2': check_labels_instructions,
    '3.3.3': check_error_suggestion,
    '3.3.4': check_error_prevention,
    '4.1.2': check_input_labels,
}
