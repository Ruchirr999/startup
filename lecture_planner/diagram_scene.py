"""Generic drawing vocabulary. No subject layouts or diagram templates."""
import math
import re
from typing import Literal
from pydantic import Field, model_validator
from .models import Record

class Primitive(Record):
    id: str
    kind: Literal['text','box','line','circle','ellipse','path']
    element_id: str | None = None
    x: float = 0
    y: float = 0
    width: float = 0
    height: float = 0
    radius: float = 0
    points: list[list[float]] = Field(default_factory=list)
    path_data: str = ''
    text: str = ''
    size: float = 18
    anchor: Literal['start','middle','end'] = 'middle'
    stroke: str = '#223b45'
    fill: str = 'none'
    stroke_width: float = 2
    arrow: bool = False

    @model_validator(mode='after')
    def valid_shape(self):
        for key in ['x','y','width','height','radius','size','stroke_width']:
            v=getattr(self,key)
            if not math.isfinite(v) or abs(v)>10000:raise ValueError('Invalid drawing number')
        if self.stroke_width<0 or self.size<=0:raise ValueError('Invalid stroke/font size')
        for color in [self.stroke,self.fill]:
            if color!='none' and not re.fullmatch(r'#[0-9A-Fa-f]{6}',color):raise ValueError('Use hex colors or none')
        if self.kind in ('box','ellipse') and (self.width<=0 or self.height<=0):raise ValueError('Shape dimensions must be positive')
        if self.kind=='circle' and self.radius<=0:raise ValueError('Circle radius must be positive')
        if self.kind=='line':
            if len(self.points)<2 or any(len(p)!=2 or any(not math.isfinite(v) or abs(v)>10000 for v in p) for p in self.points):raise ValueError('Line needs finite coordinate pairs')
        if self.kind=='path':
            if len(self.path_data)>10000 or not re.fullmatch(r'[MmLlHhVvCcSsQqTtAaZz0-9eE+.,\s-]+',self.path_data) or not self.path_data.lstrip().startswith(('M','m')):raise ValueError('Invalid SVG path data')
        return self

class DiagramScene(Record):
    diagram_id: str
    width: float = Field(ge=100,le=4000)
    height: float = Field(ge=100,le=4000)
    primitives: list[Primitive] = Field(min_length=1)
    notes: list[str]

    @model_validator(mode='after')
    def unique_ids(self):
        if len(self.primitives)>500:raise ValueError('Too many drawing primitives')
        ids=[p.id for p in self.primitives]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate primitive IDs')
        return self
