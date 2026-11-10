/* Preserve TeX before Markdown consumes escapes, underscores or line breaks. */
(() => {
  if (!window.marked || !window.katex) return;
  const escape = text => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const parser = new marked.Marked({extensions: [{
    name: 'vernaMath', level: 'inline',
    start: source => source.search(/\$|\\[([]/),
    tokenizer(source) {
      const patterns = [
        [/^\$\$([\s\S]+?)\$\$/, true],
        [/^\\\[([\s\S]+?)\\\]/, true],
        [/^\\\(([\s\S]+?)\\\)/, false],
        [/^\$(?!\$)([^\s$](?:[^$\n]*?[^\s$])?)\$(?!\d)/, false]
      ];
      for (const [pattern, display] of patterns) {
        const match = pattern.exec(source);
        if (match && match[1].length <= 10000) return {
          type: 'vernaMath', raw: match[0], tex: match[1], display
        };
      }
    },
    renderer(token) {
      return `<span class="verna-math${token.display ? ' verna-math-display' : ''}">${escape(token.tex)}</span>`;
    }
  }]});
  window.vernaMath = {
    parse: text => parser.parse(text, {breaks: true, gfm: true}),
    render(container) {
      for (const node of container.querySelectorAll('.verna-math')) {
        if (node.closest('pre, code')) continue;
        katex.render(node.textContent, node, {
          displayMode: node.classList.contains('verna-math-display'),
          throwOnError: false, trust: false, maxExpand: 1000, maxSize: 20,
          output: 'htmlAndMathml'
        });
      }
    }
  };
})();
