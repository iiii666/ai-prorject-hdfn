"""OpenAI Responses API를 흉내 내는 가짜 클라이언트. 테스트와 샘플 시연(demo) 모드에서 쓴다."""
import itertools
import json
import time
from dataclasses import dataclass, field

_ids = itertools.count(1)


@dataclass
class Usage:
    input_tokens: int
    output_tokens: int

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


@dataclass
class FakeCall:
    name: str
    arguments: str
    call_id: str = field(default_factory=lambda: f"call_{next(_ids)}")
    type: str = "function_call"

    def model_dump(self, **_):
        return {"type": "function_call", "name": self.name, "arguments": self.arguments,
                "call_id": self.call_id}


@dataclass
class FakeMessage:
    text: str
    type: str = "message"

    def model_dump(self, **_):
        return {"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": self.text}]}


class FakeResponse:
    def __init__(self, output, usage=(0, 0), model="demo-rules"):
        self.output = output
        self.usage = Usage(*usage)
        self.model = model

    @property
    def output_text(self):
        return "".join(i.text for i in self.output if i.type == "message")


def call(_tool, **args):
    return [FakeCall(_tool, json.dumps(args, ensure_ascii=False))]


def text(t):
    return [FakeMessage(t)]


class ScriptedModel:
    """정해진 순서대로 응답한다. 각 단계는 call()/text() 결과 또는 (요청 kwargs)->출력 목록 함수."""

    def __init__(self, steps, usage=(100, 20), delay=0.0, model="fake"):
        self.steps, self.usage, self.delay, self.model, self.i = list(steps), usage, delay, model, 0
        self.requests = []

    def __call__(self, kw):
        self.requests.append(kw)
        if self.delay:
            time.sleep(self.delay)
        step = self.steps[min(self.i, len(self.steps) - 1)]
        self.i += 1
        items = step(kw) if callable(step) else step
        # 같은 호출을 반복해도 call_id가 겹치지 않게 새로 만든다.
        items = [FakeCall(x.name, x.arguments) if isinstance(x, FakeCall) else x for x in items]
        return FakeResponse(items, self.usage, self.model)


class _Responses:
    def __init__(self, responder):
        self.responder = responder

    def create(self, **kw):
        return self.responder(kw)


class FakeClient:
    def __init__(self, responder):
        self.responses = _Responses(responder)
