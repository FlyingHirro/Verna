"""Incrementally separate raw reasoning markers without leaking split tags."""
class ThoughtStream:
    TAGS = {'<think>': True, '</think>': False, '<thought>': True,
            '</thought>': False, '<|channel>thought': True, '<channel|>': False}

    def __init__(self, reasoning_only=False):
        self.pending = ''
        self.thinking = False
        self.code = 0
        self.reasoning_only = reasoning_only

    def feed(self, text, final=False):
        self.pending += text
        answer, thoughts = [], []
        while self.pending:
            target = thoughts if self.reasoning_only or self.thinking else answer
            if self.pending[0] not in '<`\\':
                offsets = [self.pending.find(c) for c in '<`\\']
                end = min((i for i in offsets if i >= 0), default=len(self.pending))
                target.append(self.pending[:end]);self.pending = self.pending[end:];continue
            if not self.thinking and self.pending[0] == '\\':
                if len(self.pending) == 1 and not final:break
                target.append(self.pending[:2]);self.pending = self.pending[2:];continue
            if not self.thinking and self.pending[0] == '`':
                count = len(self.pending) - len(self.pending.lstrip('`'))
                if count == len(self.pending) and not final:break
                if self.code == count:self.code = 0
                elif not self.code:self.code = count
                target.append(self.pending[:count]);self.pending = self.pending[count:];continue
            if not self.code and self.pending[0] == '<':
                lower = self.pending.lower()
                tag = next((tag for tag in self.TAGS if lower.startswith(tag)), None)
                if tag:
                    if not self.reasoning_only:
                        self.thinking = self.TAGS[tag]
                    self.pending = self.pending[len(tag):]
                    continue
                if any(tag.startswith(lower) for tag in self.TAGS):
                    if final:self.pending = ''
                    break
            target.append(self.pending[0]);self.pending = self.pending[1:]
        return ''.join(answer), ''.join(thoughts)


def visible_text(text):
    return ThoughtStream().feed(text, final=True)[0]
