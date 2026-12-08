import json
import os
import re
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

ALLOWED = {'fast': ('slow_down', 'ease_out'), 'slow': ('speed_up', 'steady_start'),
           'steady': ('keep_pace', 'relax_grip'), 'reverse': ('keep_direction',)}
TEXT = {'slow_down': '회전 속도를 조금 줄여 보세요.', 'ease_out': '손목에 힘을 빼고 천천히 회전하세요.',
        'speed_up': '회전 속도를 조금 높여 보세요.', 'steady_start': '시작부터 일정한 속도로 돌려 보세요.',
        'keep_pace': '이 구간의 속도를 다음 촬영에서도 유지해 보세요.',
        'relax_grip': '편안하게 잡고 현재 속도를 유지하세요.', 'keep_direction': '선택한 촬영 방향으로 계속 돌려 주세요.'}


class Item(BaseModel):
    model_config = ConfigDict(extra='forbid')
    segment_id: str = Field(min_length=1, max_length=12)
    action: Literal['slow_down', 'ease_out', 'speed_up', 'steady_start', 'keep_pace', 'relax_grip', 'keep_direction']
    tip: str = Field(min_length=5, max_length=120)


class AdviceService:
    def __init__(self, store, send=None, key=None):
        self.store = store
        self.key = os.environ.get('FACTCHAT_API_KEY', '') if key is None else key
        self.send = send or self._request

    def _request(self, payload):
        base = os.environ.get('FACTCHAT_BASE_URL', 'https://factchat-cloud.mindlogic.ai/v1/gateway').rstrip('/')
        model = os.environ.get('FACTCHAT_MODEL', '')
        if not model:
            raise ValueError('model is not configured')
        response = httpx.post(base + '/chat/completions/', headers={'Authorization': 'Bearer ' + self.key},
            json={'model': model, 'messages': [
                {'role': 'system', 'content': (
                    '휴대폰 팬 촬영 코치입니다. 제공한 구간의 속도 상태에 맞춰 우선 개선할 구간을 최대 세 개 고르세요. '
                    'JSON 객체 {"items":[{"segment_id":"s1","action":"slow_down","tip":"회전 속도를 조금 줄여 보세요."}]}만 반환하세요. '
                    '각 구간에 지정한 allowed_actions 중 하나를 선택하세요. tip은 짧은 한국어 한 문장으로, 숫자·시각·단위·마크업 없이 쓰세요. '
                    '카메라 영상의 내용이나 화질을 추측하지 마세요. 촬영 제목은 사용하지 않습니다.')},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
            ], 'max_tokens': 600}, timeout=httpx.Timeout(25, connect=5))
        response.raise_for_status()
        return response.json()['choices'][0]['message']['content']

    def _select(self, record):
        candidates = [s for s in record['analysis']['segments'] if s['end'] - s['start'] >= .15]
        target = record['analysis']['target_speed']
        return sorted(candidates, key=lambda s: (s['state'] != 'steady', abs(s['speed'] - target) * (s['end'] - s['start'])), reverse=True)[:6]

    @staticmethod
    def _render(segment, action, tip):
        return {'segment_id': segment['id'], 'start': segment['start'], 'end': segment['end'],
                'speed': segment['speed'], 'action': action, 'text': tip}

    def _fallback(self, record, selected):
        self.store.event(record['id'], 'fallbacks')
        return {'source': 'rules', 'items': [self._render(s, ALLOWED[s['state']][0], TEXT[ALLOWED[s['state']][0]]) for s in selected[:3]]}

    def generate(self, record):
        """검증된 구간만 조언에 쓰며, JSON 오류는 한 번 재시도한다."""
        selected = self._select(record)
        if not self.key or not selected:
            return self._fallback(record, selected)
        payload = {'target_speed': record['analysis']['target_speed'], 'segments': [s | {'allowed_actions': ALLOWED[s['state']]} for s in selected]}
        parsed = None
        for attempt in range(2):
            self.store.event(record['id'], 'calls')
            try:
                reply = self.send(payload)
                if not isinstance(reply, str) or len(reply) > 12000:
                    raise ValueError('invalid reply')
            except Exception:
                self.store.event(record['id'], 'failures')
                return self._fallback(record, selected)
            try:
                parsed = json.loads(reply)
                break
            except json.JSONDecodeError:
                if attempt == 1:
                    self.store.event(record['id'], 'failures')
                    return self._fallback(record, selected)
        items = parsed.get('items') if isinstance(parsed, dict) else None
        if not isinstance(items, list) or len(items) > 20:
            self.store.event(record['id'], 'discarded')
            return self._fallback(record, selected)
        by_id = {s['id']: s for s in selected}
        accepted, seen = [], set()
        for raw in items:
            try:
                item = Item.model_validate(raw)
                segment = by_id[item.segment_id]
                if item.action not in ALLOWED[segment['state']] or re.search(r'[\d<>\[\]{}\n]|https?://', item.tip) or item.segment_id in seen:
                    raise ValueError('unsupported advice')
                seen.add(item.segment_id)
                accepted.append(self._render(segment, item.action, item.tip))
            except (ValidationError, KeyError, ValueError, TypeError):
                self.store.event(record['id'], 'discarded')
        if not accepted:
            return self._fallback(record, selected)
        return {'source': 'llm', 'items': accepted[:3]}
