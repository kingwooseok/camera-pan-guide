import math
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Finite = Annotated[float, Field(allow_inf_nan=False)]
LinearAcceleration = Annotated[Finite, Field(ge=-200, le=200)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Sample(StrictModel):
    t: Annotated[Finite, Field(ge=0, le=120)]
    alpha: Annotated[Finite, Field(ge=-2000, le=2000)]
    beta: Annotated[Finite, Field(ge=-2000, le=2000)]
    gamma: Annotated[Finite, Field(ge=-2000, le=2000)]
    # 브라우저가 제공한 중력 제외 가속도(m/s²); 없는 축은 추정하지 않는다.
    acceleration: tuple[LinearAcceleration, LinearAcceleration, LinearAcceleration] | None = None


class Calibration(StrictModel):
    bias: tuple[Finite, Finite, Finite]
    axis: tuple[Finite, Finite, Finite]

    @model_validator(mode='after')
    def validate_axis(self):
        if abs(math.sqrt(sum(x*x for x in self.axis)) - 1) > .01:
            raise ValueError('촬영 축을 다시 보정해 주세요.')
        if max(map(abs, self.bias)) > 10:
            raise ValueError('휴대폰을 멈춘 상태에서 보정해 주세요.')
        return self


class Capture(StrictModel):
    id: UUID
    title: str = Field(default='팬 촬영', min_length=1, max_length=60)
    target_angle: Annotated[Finite, Field(ge=10, le=360)]
    target_duration: Annotated[Finite, Field(ge=2, le=30)]
    direction: Literal['right', 'left']
    audio: bool
    duration: Annotated[Finite, Field(ge=.5, le=120)]
    media_offset: Annotated[Finite, Field(ge=-1, le=1)] = 0
    mime_type: str = Field(max_length=100)
    calibration: Calibration
    samples: list[Sample] = Field(min_length=10, max_length=30000)
    orientation: Literal['portrait', 'landscape'] = 'landscape'
    completion_reason: Literal['target_reached', 'manual', 'time_limit', 'sensor_lost',
                               'orientation_changed', 'hidden', 'error'] = 'manual'

    @model_validator(mode='after')
    def validate_record(self):
        if self.mime_type.split(';')[0] not in ('video/webm', 'video/mp4'):
            raise ValueError('지원하는 영상 형식은 WebM과 MP4입니다.')
        if any(b.t <= a.t for a, b in zip(self.samples, self.samples[1:])):
            raise ValueError('센서 기록의 시각이 순서대로 증가해야 합니다.')
        if self.samples[-1].t > self.duration + .05:
            raise ValueError('센서 기록이 촬영 시간을 벗어났습니다.')
        if self.samples[-1].t - self.samples[0].t < .4:
            raise ValueError('센서 기록이 너무 짧습니다. 다시 촬영해 주세요.')
        return self
