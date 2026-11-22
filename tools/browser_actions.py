"""Browser actions and bounded observations; all Playwright objects stay on the worker."""
import math
import fnmatch
import time
import uuid
from pathlib import Path

from tools import execution_control as execution
from tools.browser_snapshot import SNAPSHOT
from tools.toolkit_support import DATA_DIR, result
from tools.url_guard import loopback_origin


TARGET_KEYS = ('ref', 'selector', 'role', 'label', 'placeholder', 'test_id')


def integer(args, key, default, low, high):
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f'{key} must be an integer in {low}..{high}')
    return value


class BrowserActions:
    def _remaining(self):
        return max(1, int(execution.current().remaining(self.action_timeout/1000) * 1000))

    @staticmethod
    def _clear_refs(session):
        for _, handle in session.pop('refs', {}).values():
            try:
                handle.dispose()
            except Exception:
                pass  # A navigation may already have destroyed the context.

    def _attach_page(self, session, page):
        from tools.browser_diagnostics import PageDiagnostics
        self._tab_id(session, page)
        session.setdefault('diagnostics', {})[page] = PageDiagnostics(page)
        def closed():
            session.get('diagnostics', {}).pop(page, None)
            session.get('tab_ids', {}).pop(page, None)
        page.on('close', closed)
        def dialog_event(dialog):
            accept = session.get('dialog_accept', False)
            session['dialogs'].append({'type': dialog.type, 'message': dialog.message[:1000],
                                      'decision': 'accepted' if accept else 'dismissed'})
            del session['dialogs'][:-20]
            if accept:
                dialog.accept(session.get('dialog_text', ''))
            else:
                dialog.dismiss()
        page.on('dialog', dialog_event)

    @staticmethod
    def _tab_id(session, page):
        identities = session.setdefault('tab_ids', {})
        if page not in identities:
            session['tab_counter'] = session.get('tab_counter', 0) + 1
            identities[page] = 't' + str(session['tab_counter'])
        return identities[page]

    @staticmethod
    def _diagnostics(session, page, detailed=False):
        collector = session.get('diagnostics', {}).get(page)
        return collector.snapshot(detailed) if collector else {}

    @staticmethod
    def _wait_kind(args):
        conditions = [name for name in ('text', 'url_pattern', 'load_state', 'seconds') if name in args]
        if any(args.get(key) is not None for key in TARGET_KEYS):
            conditions.append('target')
        if len(conditions) > 1:
            raise ValueError('wait requires exactly one condition: target, text, url_pattern, load_state or seconds.')
        kind = conditions[0] if conditions else 'seconds'
        if kind in {'text', 'url_pattern'} and (not isinstance(args[kind], str) or not args[kind]):
            raise ValueError(f'wait {kind} must be a nonempty string.')
        if kind == 'load_state' and args[kind] not in {'domcontentloaded', 'load', 'networkidle'}:
            raise ValueError('Invalid load_state; choose domcontentloaded, load or networkidle.')
        if 'text_absent' in args and (kind != 'text' or not isinstance(args['text_absent'], bool)):
            raise ValueError('text_absent requires a text wait and a boolean value.')
        return kind

    def _wait_condition(self, page, args, kind):
        from playwright.sync_api import Error, TimeoutError as PlaywrightTimeout
        deadline = time.monotonic() + self._remaining()/1000
        while True:
            execution.check()
            matched = False
            if kind == 'text':
                try:
                    present = page.evaluate('(text) => !!document.body && document.body.innerText.includes(text)', args['text'])
                    matched = present != args.get('text_absent', False)
                except Error as exc:
                    if not any(message in str(exc) for message in (
                            'Execution context was destroyed', 'Cannot find context with specified id')):
                        raise
                    # A redirect may replace the document between read polls.
                    # Recheck the condition in its successor; never replay actions.
            elif kind == 'url_pattern':
                matched = fnmatch.fnmatchcase(page.url, args['url_pattern'])
            elif kind == 'load_state':
                try:
                    page.wait_for_load_state(args[kind], timeout=min(100, self._remaining()))
                    matched = True
                except PlaywrightTimeout:
                    pass
            if matched:
                return
            if time.monotonic() >= deadline:
                raise PlaywrightTimeout(f'Page did not satisfy wait condition {kind} within timeout_ms.')
            self._wait(page, .025)

    def _target(self, session, page, args):
        supplied = [key for key in TARGET_KEYS if args.get(key) is not None]
        if len(supplied) != 1:
            raise ValueError('Supply exactly one target: ref, selector, role (+name), label, placeholder or test_id.')
        if supplied == ['ref']:
            record = session.get('refs', {}).get(args['ref'])
            if record is None or record[0] is not page:
                raise ValueError('Unknown or expired ref. Inspect the current tab and use a ref from its latest snapshot.')
            handle = record[1]
            try:
                connected = handle.evaluate('(e) => e.isConnected')
            except Exception:
                connected = False
            waiting_for_removal = args.get('action') == 'wait' and args.get('state') in {'hidden', 'detached'}
            if not connected and not waiting_for_removal:
                raise ValueError('Stale ref: observed element was removed or its document navigated. Inspect again.')
            return handle
        frames = session.get('frames', page.frames)
        index = integer(args, 'frame', 0, 0, max(0, len(frames)-1))
        frame = frames[index]
        if frame not in page.frames:
            raise ValueError('Frame detached. Inspect again before acting.')
        exact = args.get('exact', True)
        if 'selector' in supplied:
            target = frame.locator(args['selector'])
        elif 'role' in supplied:
            if not args.get('name'):
                raise ValueError('role requires name; use a ref when the accessible name is empty.')
            target = frame.get_by_role(args['role'], name=args['name'], exact=exact)
        elif 'label' in supplied:
            target = frame.get_by_label(args['label'], exact=exact)
        elif 'placeholder' in supplied:
            target = frame.get_by_placeholder(args['placeholder'], exact=exact)
        else:
            target = frame.get_by_test_id(args['test_id'])
        # Do not silently choose the first of several matches.
        if target.count() > 1:
            raise ValueError('Ambiguous target: multiple elements match. Inspect and choose an exact ref.')
        return target

    def _snapshot(self, session_id, session, args):
        from playwright.sync_api import Error
        page = session['page']
        limit = integer(args, 'limit', 12000, 100, 30000)
        offset = integer(args, 'offset', 0, 0, 1_000_000)
        control_limit = integer(args, 'controls_limit', 100, 1, 200)
        control_offset = integer(args, 'controls_offset', 0, 0, 1_000_000)
        ready = """() => !!document.body && (!!document.body.innerText.trim() ||
            [...document.querySelectorAll('a,button,input,textarea,select,[role],[contenteditable=true]')]
                .some(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden'))"""
        if not page.evaluate(ready):
            deadline = time.monotonic() + min(2, self._remaining()/1000)
            while time.monotonic() < deadline and not page.evaluate(ready):
                self._wait(page, min(.05, max(0, deadline-time.monotonic())))
        self._clear_refs(session)
        session['frames'] = list(page.frames)
        if 'frame' in args:
            indices = [integer(args, 'frame', 0, 0, len(session['frames'])-1)]
        else:
            indices = list(range(min(32, len(session['frames']))))
        frames, controls, headings, texts = [], [], [], []
        total_controls = 0
        total_text = 0
        viewport = None
        ready_state = None
        # Full text is bounded even for find; returned text is paginated below.
        read_budget = 1_000_000 if args['action'] == 'find' else min(1_000_000, offset+limit+1)
        for index in indices:
            execution.check()
            frame = session['frames'][index]
            info = {'frame': index, 'url': frame.url, 'name': frame.name,
                    'text_offset': total_text+len(texts)}
            frames.append(info)
            snapshot = None
            try:
                if index != 0:
                    host = frame.frame_element()
                    try:
                        box = host.bounding_box()
                        view = page.viewport_size
                        info['visible'] = bool(box and box['width']>0 and box['height']>0
                            and box['x']+box['width']>0 and box['y']+box['height']>0
                            and (not view or box['x']<view['width'] and box['y']<view['height']))
                    finally:
                        host.dispose()
                    if not info['visible'] and 'frame' not in args:
                        info.update(controls_total=0,text_total=0,notice='Hidden/off-screen iframe excluded from the visible page snapshot.')
                        continue
                snapshot = frame.evaluate_handle(SNAPSHOT, {
                    'offset': max(0, control_offset-total_controls),
                    'limit': max(0, control_limit-len(controls)),
                    'textLimit': max(0, read_budget-sum(len(t) for t in texts)-len(texts)),
                })
                data = snapshot.evaluate('(s) => s.data')
                nodes = snapshot.get_property('elements')
                try:
                    properties = nodes.get_properties()
                finally:
                    nodes.dispose()
                for key, handle in properties.items():
                    element = handle.as_element()
                    if element is None:
                        handle.dispose()
                        continue
                    control = data['controls'][int(key)]
                    self.ref_counter += 1
                    ref = f'e{self.ref_counter}'
                    control.update(ref=ref, frame=index)
                    session.setdefault('refs', {})[ref] = (page, element)
                    controls.append(control)
                total_controls += data['total']
                info['controls_total'] = data['total']
                info['text_total'] = data['text_total']
                # Frame text boundaries are exposed separately, never invented as DOM text.
                texts.append(data['text'])
                total_text += data['text_total']
                headings.extend(dict(h, frame=index) for h in data['headings'])
                if index == 0 or viewport is None:
                    viewport, ready_state = data['viewport'], data['ready_state']
            except Error as exc:
                if index == 0:
                    raise
                info['error'] = str(exc)[:400]
            finally:
                if snapshot is not None:
                    snapshot.dispose()
        text = '\n'.join(texts)
        total_text += max(0, len(texts)-1)
        state = 'content' if total_text or total_controls else 'empty'
        tabs = self._tabs(session)
        output = {'session': session_id, 'url': page.url, 'title': page.title(),
                  'tab': next(t['tab'] for t in tabs if t['active']),
                  'tab_id': self._tab_id(session, page), 'tabs': tabs,
                  'text': text[offset:offset+limit], 'text_offset': offset, 'text_total': total_text,
                  'text_truncated': offset+limit < total_text,
                  'next_offset': offset+limit if offset+limit < total_text else None,
                  'controls': controls, 'controls_total': total_controls,
                  'next_controls_offset': control_offset+len(controls) if control_offset+len(controls) < total_controls else None,
                  'frames': frames, 'frames_truncated': len(indices) < len(session['frames']) and 'frame' not in args,
                  'headings': headings[:100], 'viewport': viewport, 'inspection_state': state,
                  'ready_state': ready_state, 'dialogs': list(session['dialogs']),
                  'network': self._diagnostics(session, page),
                  'notice': None if state == 'content' else 'No text or controls were observed. The page may still be loading, blocked, or failed. Wait for an observed selector or inspect a screenshot; do not invent form fields.'}
        if args['action'] == 'find':
            query = args.get('query', '')
            if not isinstance(query, str) or not query.strip():
                raise ValueError('find requires a nonempty query.')
            # Escaped regular expressions preserve literal matching and Unicode offsets.
            import re
            matches = []
            for match in re.finditer(re.escape(query), text, flags=re.IGNORECASE):
                start = match.start()
                matches.append({'offset': start, 'excerpt': text[max(0,start-100):start+len(query)+160]})
                if len(matches) >= 50:
                    break
            output.update(matches=matches, search_truncated=len(text) < total_text,
                          matches_limit_reached=len(matches) == 50)
        return output

    def _tabs(self, session):
        return [{'tab': i, 'tab_id': self._tab_id(session, p), 'url': p.url, 'active': p is session['page']}
                for i, p in enumerate(session['context'].pages)]

    def _execute(self, args):
        from playwright.sync_api import Error, TimeoutError as PlaywrightTimeout
        action = args['action']
        actions = {'open','navigate','inspect','read','find','click','type','fill','press','hover',
                   'select','check','scroll','screenshot','evaluate','wait','tabs','new_tab',
                   'select_tab','close_tab','back','forward','reload','close','observe','click_at','diagnostics'}
        if action not in actions:
            raise ValueError('unknown action')
        self.action_timeout = integer(args, 'timeout_ms', 15000, 100, 60000)
        if args.get('vision', 'auto') not in {'auto','always','off'}:
            raise ValueError('vision must be auto, always or off.')
        # Validate observation arguments before any action can have external effects.
        for key, default, low, high in [('limit',12000,100,30000), ('offset',0,0,1_000_000),
                ('controls_limit',100,1,200), ('controls_offset',0,0,1_000_000)]:
            integer(args, key, default, low, high)
        if action == 'find' and (not isinstance(args.get('query'), str) or not args['query'].strip()):
            raise ValueError('find requires a nonempty query.')
        wait_kind = self._wait_kind(args) if action == 'wait' else None
        if action in {'select_tab','close_tab'} and 'tab' in args and 'tab_id' in args:
            raise ValueError('Supply tab_id or tab, never both.')
        preview_origin = None
        if action in {'open', 'navigate', 'new_tab'}:
            url = args.get('url', '')
            preview_origin = loopback_origin(url)
            error = None if preview_origin else self._validate_url(url)
            if error:
                raise ValueError(error)
        if action == 'open':
            self._launch()
            for key, old in list(self.sessions.items()):
                if time.monotonic()-old['used'] > 1800:
                    self._clear_refs(old)
                    old['context'].close()
                    del self.sessions[key]
            if len(self.sessions) >= 8:
                raise ValueError('8 sessions already open; close a session first')
            context = self.browser.new_context(service_workers='block', accept_downloads=False,
                                               viewport={'width': 1440, 'height': 900})
            preview_origins = set()
            context.route('**/*', self._route)
            # Playwright checks the last registered route first. Only an
            # explicit tool navigation can add a loopback origin to this set.
            context.route(lambda url: loopback_origin(url) in preview_origins, lambda route: route.continue_())
            if hasattr(context, 'route_web_socket'):
                context.route_web_socket('**/*', lambda socket: self._route_web_socket(socket, preview_origins))
            session_id = uuid.uuid4().hex[:12]
            session = {'context': context, 'page': None, 'used': time.monotonic(), 'refs': {}, 'dialogs': [],
                       'vision': args.get('vision', 'auto'), 'preview_origins': preview_origins}
            context.on('page', lambda page: self._attach_page(session, page))
            session['page'] = context.new_page()
            self.sessions[session_id] = session
        else:
            session_id = args.get('session', '')
            if session_id not in self.sessions:
                if self.sessions:
                    raise ValueError('Missing or unknown session. Include session in this call. Existing session IDs: '
                                     + ', '.join(self.sessions) + '. Reuse the intended existing session; do not open another.')
                raise ValueError('No browser sessions exist; call browser open first, then include its returned session in every call.')
            session = self.sessions[session_id]
            session['used'] = time.monotonic()
            if 'vision' in args:
                session['vision'] = args['vision']
        context, page = session['context'], session['page']
        if args['action'] not in {'observe','inspect','read','find','tabs','diagnostics','screenshot','wait','click_at'} and session.get('visual_target'):
            session['visual_target']['used'] = True
        session.update(dialog_accept=bool(args.get('dialog_accept', False)), dialog_text=args.get('dialog_text', ''))
        try:
            if action == 'close':
                self._clear_refs(session)
                context.close()
                del self.sessions[session_id]
                return result({'closed': session_id})
            if action == 'tabs':
                return result({'session': session_id, 'tabs': self._tabs(session)})
            if action in {'select_tab', 'close_tab'}:
                if 'tab_id' in args:
                    candidates = [i for i, candidate in enumerate(context.pages)
                                  if self._tab_id(session, candidate) == args['tab_id']]
                    if not candidates:
                        raise ValueError('Unknown or closed tab_id. Use tabs to inspect the remaining stable tab IDs.')
                    index = candidates[0]
                else:
                    index = integer(args, 'tab', context.pages.index(page) if page in context.pages else 0, 0, len(context.pages)-1)
                chosen = context.pages[index]
                if action == 'select_tab':
                    page = session['page'] = chosen
                else:
                    chosen.close()
                    if not context.pages:
                        self._clear_refs(session)
                        context.close()
                        del self.sessions[session_id]
                        return result({'closed': session_id, 'reason': 'last tab closed'})
                    if chosen is page:
                        page = session['page'] = context.pages[min(index, len(context.pages)-1)]
            elif page.is_closed():
                if not context.pages:
                    raise ValueError('Active page closed; close the session and open a new one.')
                page = session['page'] = context.pages[-1]
                self._clear_refs(session)
                if action not in {'inspect', 'observe', 'read', 'find', 'diagnostics'}:
                    raise ValueError('Active tab closed; another tab selected. Inspect before acting.')
            page.set_default_timeout(self._remaining())
            page.set_default_navigation_timeout(self._remaining())
            if action == 'diagnostics':
                return result({'session': session_id, 'url': page.url,
                               'tab_id': self._tab_id(session, page), 'tabs': self._tabs(session),
                               'network': self._diagnostics(session, page, detailed=True)})
            if action in {'open', 'navigate', 'new_tab'}:
                previous = page
                if action == 'new_tab':
                    page = context.new_page()
                    page.set_default_timeout(self._remaining())
                preview_origins = session['preview_origins']
                if preview_origin:
                    preview_origins.add(preview_origin)
                try:
                    page.goto(args['url'], wait_until='domcontentloaded', timeout=self._remaining())
                    session['page'] = page
                except Exception:
                    if action == 'open':
                        context.close()
                        del self.sessions[session_id]
                    elif action == 'new_tab':
                        page.close()
                        session['page'] = previous
                    raise
            elif action in {'back', 'forward', 'reload'}:
                method = {'back': page.go_back, 'forward': page.go_forward, 'reload': page.reload}[action]
                method(wait_until='domcontentloaded', timeout=self._remaining())
            elif action == 'click_at':
                visual = session.get('visual_target',{})
                if (visual.get('screenshot_id') != args.get('screenshot_id') or visual.get('used',True)
                        or visual.get('page') is not page or visual.get('url') != page.url
                        or time.time()-visual.get('captured_at',0)>180):
                    raise ValueError('Expired visual target. Call observe and use its latest screenshot_id and original pixel coordinates.')
                x=integer(args,'x',None,0,visual['width']-1)
                y=integer(args,'y',None,0,visual['height']-1)
                if page.viewport_size != {'width':visual['width'],'height':visual['height']}:
                    raise ValueError('Viewport changed. Observe again before clicking pixels.')
                visual['used']=True
                page.mouse.click(x,y)
                self._wait(page,.2)
            elif action in {'click','type','fill','press','hover','select','check','scroll','wait'}:
                target = None
                custom_selection_started = False
                selection = None
                submission = None
                try:
                    if any(args.get(key) is not None for key in TARGET_KEYS):
                        target = self._target(session, page, args)
                    if action in {'click','type','fill','hover','select','check'} and target is None:
                        raise ValueError('This action requires an observed target (prefer ref).')
                    if action == 'click':
                        submit = target.evaluate('e => (e.tagName==="BUTTON" || e.tagName==="INPUT") && e.type==="submit" && (!!e.form || e.getAttribute("type")==="submit")')
                        before_url = page.url
                        target.click(timeout=self._remaining())
                        if submit:
                            submission = {'state':'unverified','url_before':before_url,
                                'notice':'Submit was clicked, but external success is NOT verified. Inspect fresh page state and confirm the actual result before claiming account creation, sending, or saving. Do not replay this submission.'}
                            self._wait(page, min(1, self._remaining()/1000))
                    elif action in {'type','fill'}:
                        kind = target.evaluate('e=>({tag:e.tagName.toLowerCase(),editable:e.isContentEditable,role:e.getAttribute("role")})')
                        if kind['role']=='combobox' and kind['tag'] not in {'input','textarea'} and not kind['editable']:
                            from tools.browser_select import select_custom
                            custom_selection_started = True
                            selection = select_custom(self, page, target, {**args,'option_label':args['text']})
                        else:
                            target.fill(args['text'], timeout=self._remaining())
                    elif action == 'press':
                        if target is not None:
                            target.press(args['key'], timeout=self._remaining())
                        else:
                            page.keyboard.press(args['key'])
                    elif action == 'hover':
                        target.hover(timeout=self._remaining())
                    elif action == 'check':
                        if not isinstance(args.get('checked'), bool):
                            raise ValueError('check requires checked=true or false.')
                        target.set_checked(args['checked'], timeout=self._remaining())
                    elif action == 'select':
                        if ('values' in args) == ('option_label' in args):
                            raise ValueError('select requires either values or option_label.')
                        tag = target.evaluate('e=>e.tagName.toLowerCase()')
                        if tag != 'select':
                            from tools.browser_select import select_custom
                            custom_selection_started = True
                            selection = select_custom(self, page, target, args)
                        elif 'values' in args:
                            target.select_option(value=args['values'], timeout=self._remaining())
                        else:
                            target.select_option(label=args['option_label'], timeout=self._remaining())
                    elif action == 'scroll':
                        amount = integer(args, 'amount', 600, 1, 10000)
                        direction = args.get('direction', 'down')
                        if direction not in {'up','down','left','right'}:
                            raise ValueError('Invalid scroll direction.')
                        delta = {'up': [0,-amount], 'down': [0,amount], 'left': [-amount,0], 'right': [amount,0]}[direction]
                        if target is not None:
                            target.evaluate('(e,d) => e.scrollBy({left:d[0],top:d[1],behavior:"instant"})', delta)
                        else:
                            page.evaluate('(d) => window.scrollBy({left:d[0],top:d[1],behavior:"instant"})', delta)
                        self._wait(page, .05)
                    elif wait_kind in {'text', 'url_pattern', 'load_state'}:
                        self._wait_condition(page, args, wait_kind)
                    elif target is not None:
                        state = args.get('state', 'visible')
                        if state not in {'visible','hidden','attached','detached'}:
                            raise ValueError('Invalid wait state.')
                        # Small waits keep cancellation responsive, without repeating mutations.
                        wait_deadline = time.monotonic()+self._remaining()/1000
                        while True:
                            execution.check()
                            try:
                                if args.get('ref'):
                                    try:
                                        matches_state = target.evaluate('(e,s) => s==="attached"?e.isConnected:s==="detached"?!e.isConnected:s==="visible"?!!(e.getClientRects().length && getComputedStyle(e).visibility!=="hidden"):!(e.getClientRects().length && getComputedStyle(e).visibility!=="hidden")', state)
                                    except Error:
                                        if state not in {'hidden', 'detached'}:
                                            raise
                                        matches_state = True  # Navigated/destroyed document.
                                    if not matches_state:
                                        raise PlaywrightTimeout('Element has not reached requested state.')
                                else:
                                    target.wait_for(state=state, timeout=min(100,self._remaining()))
                                break
                            except PlaywrightTimeout:
                                execution.check()
                                if time.monotonic() >= wait_deadline:
                                    raise
                                self._wait(page, .025)
                    else:
                        seconds = float(args.get('seconds', 1))
                        if not math.isfinite(seconds) or not 0 <= seconds <= 60:
                            raise ValueError('seconds must be 0..60')
                        self._wait(page, seconds)
                except (Error, ValueError) as exc:
                    execution.check()
                    matches = None
                    details = None
                    try:
                        matches = (1 if args.get('ref') else target.count()) if target is not None else 0
                        if matches == 1:
                            details = target.evaluate('e => {const r=e.getBoundingClientRect();return {role:e.getAttribute("role"),width:r.width,height:r.height,keyboard_focusable:e.tabIndex>=0};}')
                    except Error:
                        pass
                    keyboard = details and details['role']=='combobox' and details['keyboard_focusable'] and not (details['width']>0 and details['height']>0)
                    return result({'session': session_id, 'url': page.url, 'status': 'error', 'error': str(exc)[:3000],
                                   'matched_elements': matches, 'target': details,
                                   'network': self._diagnostics(session, page),
                                   'action_performed': None if custom_selection_started else False if isinstance(exc, ValueError) or matches==0 else None,
                                   'hint': 'This combobox is a zero-area keyboard focus target. Use press with the same selector and key ArrowDown, then inspect the options.' if keyboard else
                                   'Inspect again and copy a current ref or controls[].selector. Text may come from aria-label. Do not blindly repeat: the action may have taken effect.'})
            elif action == 'evaluate':
                cdp = context.new_cdp_session(page)
                try:
                    evaluated = cdp.send('Runtime.evaluate', {'expression': args['script'], 'awaitPromise': True,
                                        'returnByValue': True, 'timeout': self._remaining()})
                    if evaluated.get('exceptionDetails'):
                        raise ValueError(str(evaluated['exceptionDetails'])[:2000])
                    encoded = result(evaluated.get('result', {}))
                    return result({'session': session_id, 'evaluation': encoded[:20000], 'truncated': len(encoded)>20000})
                finally:
                    cdp.detach()
            elif action == 'screenshot':
                path = Path(args.get('path') or DATA_DIR / 'screenshots' / f'{session_id}-{time.time_ns()}.png').expanduser().absolute()
                if path.exists():
                    raise ValueError('screenshot destination already exists')
                target = self._target(session, page, args) if any(args.get(k) is not None for k in TARGET_KEYS) else None
                path.parent.mkdir(parents=True, exist_ok=True)
                options = {'path': str(path), 'timeout': self._remaining()}
                if target is not None:
                    target.screenshot(**options)
                else:
                    page.screenshot(full_page=bool(args.get('full_page', False)), **options)
                return result({'session': session_id, 'url': page.url, 'path': str(path),
                               'next_step': 'Use analyze_image with this path to inspect the pixels.'})
            execution.check()
            # Only a successful action reaches this point. Snapshot failure never invites replay.
            try:
                observed = self._snapshot(session_id, session, args)
                if action not in {'inspect','observe','read','find','open','select_tab'}:
                    observed['action_performed'] = True
                if action in {'select','type','fill'} and selection is not None:
                    observed['selection'] = selection
                if action == 'click' and submission is not None:
                    submission['url_after'] = page.url
                    observed.update(status='incomplete', submission=submission,
                                    error='Form submitted; external outcome requires verification. Do not claim completion or repeat the submission.')
                return result(observed)
            except Error as exc:
                return result({'session': session_id, 'url': page.url, 'status': 'incomplete',
                               'action_performed': action not in {'inspect','read','find'},
                               'error': 'Action completed but page inspection failed: '+str(exc)[:1000],
                               'hint': 'Inspect current state; do not repeat the previous action.'})
        finally:
            # Explicit acceptance applies only to dialogs triggered during this call.
            session['dialog_accept'] = False
            session['dialog_text'] = ''
