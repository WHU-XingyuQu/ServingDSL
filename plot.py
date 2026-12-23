"""Generate the paper's vector figures from aggregate CSV inputs, without smoothing."""
import csv
from pathlib import Path
from statistics import median

BASE = Path(__file__).resolve().parent

def data(stem):
    with (BASE / 'data' / (stem + '.csv')).open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))

def graph(name, series, xlim, ylim, xticks, yticks, xlabel, ylabel, vertical=None):
    # Dimensions in mm so the plots retain fixed type sizes in a single column.
    w,h = 69,32
    X = lambda t: w*float(t)/xlim
    Y = lambda v: h*float(v)/ylim
    lines = [r'\begin{tikzpicture}[x=1mm,y=1mm,font=\figfont,inner sep=1.2pt]']
    put = lines.append
    put(r'\node[anchor=west] at (-9,36) {'+ylabel+'};')
    for y in yticks:
        put(rf'\draw[grid,line width=.3pt] (0,{Y(y):.3f})--({w},{Y(y):.3f});')
        put(rf'\node[anchor=east] at (-.65,{Y(y):.3f}) {{{y}}};')
    for t in xticks:
        put(rf'\draw[black!65] ({X(t):.3f},0)--++(0,-.85);')
        put(rf'\node[anchor=north] at ({X(t):.3f},-1.05) {{{t}}};')
    put(r'\draw[black!75,line width=.4pt] (0,32)--(0,0)--(69,0);')
    put(r'\node at (34.5,-7.2) {'+xlabel+'};')
    if vertical is not None:
        put(rf'\draw[black!60,thin,densely dotted] ({X(vertical):.3f},0)--++(0,32);')
        put(rf'\node[anchor=west] at ({X(vertical)+1:.3f},29) {{投放结束}};')
    for i,(label,points) in enumerate(series):
        x=24+22*i
        style = ['trace,solid','delta,dash pattern=on 3.3pt off 1.6pt'][i]+',line width=.95pt'
        put(rf'\draw[{style}] ({x},36)--++(6.5,0);')
        put(rf'\node[anchor=west] at ({x+7.3},36) {{{label}}};')
        coords = ' '.join(f'({X(t):.4f},{Y(v):.4f})' for t,v in points)
        put(rf'\draw[{style},line join=round] plot coordinates {{{coords}}};')
        if name=='sweep':
            for t,v in points+[(xlim*(x+3.25)/w,ylim*36/h)]:
                pt = f'({X(t):.4f},{Y(v):.4f})'
                if i==0:
                    put(r'\fill[trace] '+pt+r' circle[radius=1.6pt];')
                else:
                    put(r'\draw[delta,fill=white,line width=.7pt] '+pt+r' ++(-.57,-.57) rectangle ++(1.14,1.14);')
    put(r'\end{tikzpicture}')
    return '\n'.join(lines)+'\n'

def generate():
    sw = sorted((r for r in data('initial') if r['run'].startswith('sweepT/')),key=lambda r:float(r['target']))
    pts = [(label, [(r['target'],r[col]) for r in sw])
           for label,col in [('队列重建','rebuild_ms'),('缓存回收','reclaim_ms')]]
    yield 'sweep', graph('sweep',pts,37,200,[4,7,9,14,21,35],[0,50,100,150,200],
                         '目标到达率（QPS）','累计时间（ms）')
    wave = data('backlog_240')
    end = median(float(r['arrival_span_s']) for r in data('runs')
                 if r['mode']=='bare' and float(r['target'])==240)
    pts = [(label,[(r['time_s'],r[col]) for r in wave]) for label,col in [('全量重算','A'),('增量评分','I')]]
    yield 'backlog', graph('backlog',pts,30,1600,[0,5,10,15,20,25,30],[0,500,1000,1500],
                           '经过时间（s）','未完成请求数',end)

if __name__=='__main__':
    for name,source in generate():
        (BASE/'figures'/(name+'.tex')).write_bytes(source.encode('utf-8'))
