import unittest
from App.verna_core import VernaCore
from tools.thought_stream import ThoughtStream, visible_text
from tools.llamacpp_backend.provider_client import ResponseView


class ThoughtStreamTests(unittest.TestCase):
    def test_all_chunk_boundaries_and_character_chunks(self):
        for start,end in [('<thought>','</thought>'),('<think>','</think>'),('<|channel>thought','<channel|>')]:
            text='Before '+start+'private reasoning'+end+'After'
            for split in range(len(text)+1):
                parser=ThoughtStream();a,t=parser.feed(text[:split]);b,u=parser.feed(text[split:],final=True)
                self.assertEqual(a+b,'Before After')
                self.assertEqual(t+u,'private reasoning')
            parser=ThoughtStream();parts=[parser.feed(c) for c in text]+[parser.feed('',final=True)]
            self.assertEqual(''.join(a for a,t in parts),'Before After')

    def test_unfinished_tags_and_reasoning_never_leak(self):
        self.assertEqual(visible_text('Answer <thou'),'Answer ')
        self.assertEqual(visible_text('<thought>private'),'')
        self.assertEqual(visible_text('A<thought>hidden</thought>B<think>also hidden</think>C'),'ABC')

    def test_code_and_normal_markup_stay_literal(self):
        text='Use `<thought>` or ```xml\n<thought>literal</thought>\n``` and <b>HTML</b> and 2 < 3.'
        parser=ThoughtStream();parts=[parser.feed(c) for c in text]+[parser.feed('',final=True)]
        self.assertEqual(''.join(a for a,t in parts),text)
        self.assertEqual(''.join(t for a,t in parts),'')

    def test_core_routes_raw_thoughts_separately_and_saves_clean_answer(self):
        thoughts=[];events=[]
        core=VernaCore(None,persistir=False,on_pensamento=thoughts.append,on_texto=events.append)
        chunks=[ResponseView({'message':{'content':c}}) for c in '<thought>secret</thought>Answer']
        chunks.append(ResponseView({'done':True,'done_reason':'stop'}))
        result=core._acumular_stream(iter(chunks),{'role':'assistant','content':''},{},{'thinking_chars':0})
        self.assertEqual(result['message']['content'],'Answer')
        self.assertEqual(''.join(thoughts),'secret')
        self.assertEqual(''.join(e['text'] for e in events if e['kind']=='delta'),'Answer')
        self.assertEqual(result['thinking_chars'],6)
