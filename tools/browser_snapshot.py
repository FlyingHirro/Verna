"""Read-only DOM snapshot, including open shadow roots. Nodes stay in the worker."""

SNAPSHOT = r"""({offset, limit, textLimit}) => {
    const roots = [document];
    for (let i=0; i<roots.length; i++) {
        for (const e of roots[i].querySelectorAll('*')) if (e.shadowRoot) roots.push(e.shadowRoot);
    }
    const visible = e => {
        const s = getComputedStyle(e);
        return e.getClientRects().length && s.visibility !== 'hidden' && s.visibility !== 'collapse';
    };
    const name = e => {
        const root = e.getRootNode();
        const labelled = (e.getAttribute('aria-labelledby') || '').split(/\s+/)
            .map(id => root.getElementById?.(id)?.textContent || '').join(' ').trim();
        return e.getAttribute('aria-label') || labelled ||
            [...(e.labels || [])].map(l => l.innerText).join(' ').trim() ||
            e.innerText || e.getAttribute('alt') || e.placeholder || e.title || '';
    };
    const implicitRole = e => ({A:e.hasAttribute('href')?'link':null, BUTTON:'button',
        TEXTAREA:'textbox', SELECT:e.multiple?'listbox':'combobox', OPTION:'option',
        SUMMARY:'button', INPUT:({checkbox:'checkbox',radio:'radio',range:'slider',
            number:'spinbutton',button:'button',submit:'button',reset:'button',search:'searchbox'})[e.type] || 'textbox'})[e.tagName] || null;
    const all = roots.flatMap(root => [...root.querySelectorAll(
        'a[href],button,input:not([type=hidden]),textarea,select,summary,[role],[contenteditable=true],[tabindex]')])
        .filter(e => visible(e) && (e.matches('a[href],button,input,textarea,select,summary,[contenteditable=true],[tabindex]') ||
            /^(button|combobox|listbox|option|checkbox|radio|switch|textbox|searchbox|tab|menuitem|menuitemcheckbox|menuitemradio|slider|spinbutton|link|treeitem)$/.test(e.getAttribute('role'))));
    const elements = all.slice(offset, offset+limit);
    const controls = elements.map(e => {
        const inner = e.innerText || '', aria = e.getAttribute('aria-label') || '', placeholder = e.placeholder || '';
        const tag = e.tagName.toLowerCase(), role = e.getAttribute('role') || implicitRole(e), root = e.getRootNode();
        const formControl = ['input','textarea','select'].includes(tag) || e.isContentEditable;
        const secret = e.type === 'password' || /password|passwd|senha|secret|token|otp|verification|one.?time/i.test([e.name,e.id,e.autocomplete].join(' '));
        const rect=e.getBoundingClientRect(), hasClickArea=rect.width>0 && rect.height>0, keyboardFocusable=e.tabIndex>=0 && !e.matches(':disabled');
        let left=Math.max(0,rect.left),top=Math.max(0,rect.top),right=Math.min(innerWidth,rect.right),bottom=Math.min(innerHeight,rect.bottom);
        for(let p=e.parentElement;p;p=p.parentElement || p.getRootNode()?.host){
            const s=getComputedStyle(p),r=p.getBoundingClientRect();
            if(/auto|scroll|hidden|clip/.test(s.overflowX)){left=Math.max(left,r.left);right=Math.min(right,r.right);}
            if(/auto|scroll|hidden|clip/.test(s.overflowY)){top=Math.max(top,r.top);bottom=Math.min(bottom,r.bottom);}
        }
        const candidates = [];
        if(e.id)candidates.push('#' + CSS.escape(e.id));
        if(e.getAttribute('role') && aria)candidates.push(tag + '[role=' + JSON.stringify(e.getAttribute('role')) + '][aria-label=' + JSON.stringify(aria) + ']');
        if(e.name)candidates.push(tag + '[name=' + JSON.stringify(e.name) + ']');
        if(aria)candidates.push(tag + '[aria-label=' + JSON.stringify(aria) + ']');
        if(e.getAttribute('data-testid'))candidates.push('[data-testid=' + JSON.stringify(e.getAttribute('data-testid')) + ']');
        // CSS candidates inside a shadow root are only hints; refs identify the exact node.
        const selector = candidates.find(s => {try { const matches=root.querySelectorAll(s);return matches.length===1 && matches[0]===e;} catch{return false;}}) || null;
        return {tag:e.tagName,id:e.id,name:e.name,type:e.type,role,
            accessible_name:name(e).trim().slice(0,200),
            text:(inner || aria || placeholder).slice(0,160),inner_text:inner.slice(0,160),aria_label:aria.slice(0,160),
            text_source:inner ? 'inner_text' : aria ? 'aria_label' : placeholder ? 'placeholder' : 'none',selector,
            value:formControl && !secret ? String(e.isContentEditable?inner:e.value || '').slice(0,500) : null,
            value_present:formControl ? Boolean(e.isContentEditable?inner:e.value) : null,
            focused:root.activeElement===e, disabled:e.matches(':disabled') || e.getAttribute('aria-disabled')==='true',
            checked:typeof e.checked==='boolean'?e.checked:e.getAttribute('aria-checked'),
            expanded:e.getAttribute('aria-expanded'),selected:e.getAttribute('aria-selected'),
            active_descendant:e.getAttribute('aria-activedescendant'),
            controls:e.getAttribute('aria-controls') || e.getAttribute('aria-owns'),
            display_value:e.getAttribute('aria-valuetext'),
            bounds:{x:Math.round(rect.x),y:Math.round(rect.y),width:Math.round(rect.width),height:Math.round(rect.height)},
            visible_in_viewport:right>left && bottom>top,
            scrollable:e.scrollHeight>e.clientHeight+2 && /auto|scroll/.test(getComputedStyle(e).overflowY),
            has_click_area:hasClickArea,keyboard_focusable:keyboardFocusable,
            interaction_hint:role==='combobox' && keyboardFocusable && !hasClickArea ? 'press ArrowDown with this ref or selector to open options; do not click or wait for this zero-area target to be visible' : null,
            href:e.href || null, shadow_root:root!==document,
            options:tag==='select'?[...e.options].slice(0,100).map(o=>({label:o.label,value:o.value,selected:o.selected,disabled:o.disabled})):undefined};
    });
    // innerText omits input values (including passwords). Never read outerHTML.
    let text = document.body?.innerText || '';
    for (const root of roots.slice(1)) {
        const extra = [...root.children].filter(visible).map(e=>e.innerText || '').join('\n');
        if(extra) text += '\n'+extra;
    }
    return {elements, data:{controls, total:all.length, text:text.slice(0,textLimit),
        text_total:text.length, headings:roots.flatMap(root=>[...root.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')])
            .filter(visible).slice(0,60).map(e=>({level:Number(e.getAttribute('aria-level') || e.tagName.slice(1)) || null,text:(e.innerText || '').slice(0,240)})),
        viewport:{width:innerWidth,height:innerHeight,scroll_x:scrollX,scroll_y:scrollY,
            document_width:document.documentElement.scrollWidth,document_height:document.documentElement.scrollHeight},
        ready_state:document.readyState}};
}"""
