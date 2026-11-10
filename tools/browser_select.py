"""Choose one observed custom-combobox option, including delayed virtual lists."""
import json
import re
import time

from tools import execution_control as execution


def select_custom(worker, page, target, args):
    from playwright.sync_api import TimeoutError
    label = args.get('option_label')
    if not isinstance(label, str) or not label.strip() or 'values' in args:
        raise ValueError('Custom combobox requires option_label with the exact visible option text; values are only for native select.')
    element = target if args.get('ref') else target.element_handle(timeout=worker._remaining())
    frame = element.owner_frame()
    metadata = element.evaluate('''e => {const r=e.getBoundingClientRect(); return {
        role:e.getAttribute('role'),expanded:e.getAttribute('aria-expanded'),
        controls:e.getAttribute('aria-controls')||e.getAttribute('aria-owns'),
        area:r.width>0&&r.height>0,focusable:e.tabIndex>=0};}''')
    if metadata['role'] != 'combobox':
        raise ValueError('Target is neither a native select nor an ARIA combobox. Inspect/observe and target the correct control.')
    deadline = time.monotonic()+worker._remaining()/1000
    steps = []
    if metadata['expanded'] != 'true':
        if metadata['area']:
            element.click(timeout=worker._remaining())
            steps.append('opened_by_click')
        elif metadata['focusable']:
            element.press('ArrowDown', timeout=worker._remaining())
            steps.append('opened_by_keyboard')
        else:
            raise ValueError('Combobox is not an actionable mouse or keyboard target. Observe its visible parent.')
    menu = None
    # React/portal menus often mount on a later tick. Do not reopen/reclick the combo.
    while time.monotonic() < deadline:
        execution.check()
        ids = (element.get_attribute('aria-controls') or element.get_attribute('aria-owns') or metadata['controls'] or '').split()
        if ids:
            related = frame.locator(','.join('[id='+json.dumps(i)+']' for i in ids)).filter(visible=True)
            if related.count() == 1:
                menu = related
        if menu is None:
            visible = frame.locator('[role=listbox]:visible')
            if visible.count() > 1:
                raise ValueError('Several visible listboxes; combobox needs aria-controls/aria-owns to identify its menu.')
            if visible.count() == 1:
                menu = visible
        if menu is not None:
            break
        worker._wait(page, .05)
    if menu is None:
        raise TimeoutError('Combobox opened but no associated visible listbox appeared. Observe the current page; do not reopen blindly.')
    steps.append('listbox_observed')
    while menu.get_by_role('option').count() == 0 and time.monotonic() < deadline:
        execution.check()
        worker._wait(page, .05)
    # Virtual lists render only a window of options. Search within this listbox,
    # scroll its own container in bounded steps, never unrelated page controls.
    scroller = menu.evaluate_handle('''e => {
        const nodes=[e,...e.querySelectorAll('*')];
        return nodes.find(n=>n.scrollHeight>n.clientHeight+2 && /auto|scroll/.test(getComputedStyle(n).overflowY)) || e;
    }''').as_element()
    seen = set()
    for _ in range(120):
        execution.check()
        if time.monotonic() >= deadline:
            break
        option = menu.get_by_role('option', name=re.compile(r'^\s*'+re.escape(label)+r'\s*$', re.IGNORECASE))
        count = option.count()
        if count > 1:
            raise ValueError('Ambiguous option inside the observed listbox. Inspect and select its exact ref.')
        if count == 1:
            observed_label = option.inner_text(timeout=worker._remaining()).strip()
            option.click(timeout=worker._remaining())
            steps.append('option_clicked')
            # Read the resulting control state on subsequent render ticks.
            worker._wait(page, .1)
            selected = element.evaluate('''e => ({text:e.innerText||'',value:e.value||'',
                expanded:e.getAttribute('aria-expanded'),active_descendant:e.getAttribute('aria-activedescendant')})''')
            return {'requested_label': label, 'observed_option': observed_label,
                    'steps': steps, 'control_after': selected,
                    'notice': 'Option click completed. Check the returned control/page state to verify the selected value.'}
        position = scroller.evaluate('e=>({top:e.scrollTop,height:e.clientHeight,total:e.scrollHeight})')
        marker = (position['top'], position['total'])
        if marker in seen:
            break
        seen.add(marker)
        if position['top']+position['height'] >= position['total']-1:
            # A dropdown may open near the currently selected value; scan from its start once.
            if 'scanned_from_start' in steps:
                break
            scroller.evaluate('e=>e.scrollTo({top:0,behavior:"instant"})')
            steps.append('scanned_from_start')
            seen.clear()
        else:
            scroller.evaluate('e=>e.scrollBy({top:Math.max(40,e.clientHeight*.75),behavior:"instant"})')
            if 'scrolled_listbox' not in steps:
                steps.append('scrolled_listbox')
        worker._wait(page, .05)
    raise TimeoutError('Requested option was not observed in this listbox within the bounded search. Menu remains open; use observe/inspect, not a guessed option or replay.')
