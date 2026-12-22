"""MoonStem Visualizer — radial frequency-spectrum renderer."""
import math, os, shutil, subprocess, threading, queue, time, tempfile
from contextlib import suppress
from dataclasses import dataclass, asdict
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageColor

PALETTES = {'Moonlight':('#c5d6ff','#8299d9'),'Amethyst':('#cfb6ff','#8566d7'),'Ice Blue':('#b7eef8','#58a9dd'),'Silver':('#e9edf5','#b0bfd0'),'Ember':('#ffd4ad','#ca7774'),'Rose':('#ffc2df','#b86aab'),'Mint':('#baf8df','#65b7ac')}
@dataclass
class Settings:
    style:str='Ribbon + bars'
    palette:str='Moonlight'
    primary:str='#c5d6ff'
    secondary:str='#8299d9'
    opacity:float=0.69
    glow:float=0.30
    radius:float=0.16875
    x:float=0.25
    y:float=0.40
    response:float=0.65
    smoothing:float=0.5
    thickness:float=2.1
    pulse:float=0.12
    particles:bool=False
    fps:int=60
    width:int=1920
    height:int=1080
    fit:str='Fit entire image'
    template:str | None=None
    preset_version:int=2

    @classmethod
    def from_preset(cls, data):
        if not isinstance(data, dict):
            raise ValueError('Visualizer preset must contain a JSON object.')
        if data.get('preset_version', 1) == 1:
            # Legacy project presets contain a copy of the previous template defaults.
            data = data.copy()
            if data.get('radius') == .135:
                data['radius'] = cls.radius
            if data.get('y') == .55:
                data['y'] = cls.y
            data['preset_version'] = 2
        return cls(**data)

    def __post_init__(self):
        if self.preset_version != 2:
            raise ValueError('Unsupported visualizer preset version.')
        if any(type(value) is not int or value <= 0 or value % 2 for value in (self.width, self.height)):
            raise ValueError('Video dimensions must be positive even integers.')
        if self.width * self.height > 7680 * 4320:
            raise ValueError('Video dimensions exceed the supported 8K pixel count.')
        if type(self.fps) is not int or not 1 <= self.fps <= 120:
            raise ValueError('Frame rate must be an integer from 1 to 120.')
        ranges = {'opacity': (0, 1), 'glow': (0, 1), 'radius': (0.01, .5), 'x': (0, 1), 'y': (0, 1),
                  'response': (0, 2), 'smoothing': (0, 1), 'thickness': (.1, 10), 'pulse': (0, .5)}
        for name, (low, high) in ranges.items():
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{name} must be between {low} and {high}.')
        if self.style not in ('Ribbon + bars', 'Radial bars', 'Smooth ribbon'):
            raise ValueError('Unknown visualizer style.')
        if self.fit not in ('Fit entire image', 'Crop to fill'):
            raise ValueError('Unknown image fit mode.')
        if type(self.particles) is not bool:
            raise ValueError('particles must be true or false.')
        if self.template is not None and not isinstance(self.template, str):
            raise ValueError('template must be a name or null.')
        for color in (self.primary, self.secondary):
            ImageColor.getcolor(color, 'RGB')


def ffmpeg():
    p=shutil.which('ffmpeg')
    if not p: raise RuntimeError('FFmpeg is missing. Install it and add it to PATH (see README).')
    return p


def run_ffmpeg(args, cancel=lambda:False, capture=False):
    if cancel():
        raise InterruptedError('Task cancelled')
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen([ffmpeg(), *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=errors,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0) as process:
            try:
                while True:
                    if cancel():
                        raise InterruptedError('Task cancelled')
                    try:
                        result, _ = process.communicate(timeout=.1)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if process.returncode:
                    errors.seek(0)
                    raise RuntimeError(errors.read().decode(errors='replace') or f'FFmpeg exited {process.returncode}')
                return result
            except BaseException:
                if process.poll() is None:
                    process.kill()
                process.communicate()
                raise


def decode_mono(audio, sample_rate, cancel):
    raw = run_ffmpeg(['-v', 'error', '-i', str(audio), '-map', '0:a:0', '-ac', '1',
                      '-ar', str(sample_rate), '-f', 'f32le', '-'], cancel, capture=True)
    samples = np.frombuffer(raw, dtype='<f4')
    if not len(samples):
        raise ValueError('Audio file contains no samples.')
    if not np.isfinite(samples).all():
        raise ValueError('Audio file contains invalid samples.')
    return samples


def analyze(audio,fps=60,progress=lambda *a:None,smoothing=0.5,cancel=lambda:False):
    # Decode once to a mono analysis signal; the exported track is mapped separately in stereo.
    sr=24000; x=decode_mono(audio,sr,cancel)
    n=4096; bins=np.fft.rfftfreq(n,1/sr); edges=np.geomspace(35,11000,49)
    groups=[np.where((bins>=a)&(bins<b))[0] for a,b in zip(edges[:-1], edges[1:])]
    for i,g in enumerate(groups):
        if not len(g): groups[i]=np.array([np.argmin(abs(bins-np.sqrt(edges[i]*edges[i+1])))])
    pad=np.pad(x,(n//2,n//2)); frames=math.ceil(len(x)*fps/sr); result=np.empty((frames,48),np.float32)
    win=np.hanning(n).astype(np.float32)
    for i in range(frames):
        if i%100==0 and cancel(): raise InterruptedError('Analysis cancelled')
        pos=int(i*sr/fps); spec=np.abs(np.fft.rfft(pad[pos:pos+n]*win))/(n/4)
        result[i]=[float(np.sqrt(np.mean(spec[g]**2))) for g in groups]
        if i%500==0: progress(i/frames,'Analyzing frequencies…')
    # Relative per-band scaling with a noise floor, gentle compression; stable for entire song.
    ref=np.maximum(np.percentile(result,94,axis=0),0.0007)
    normalized=np.clip(result/ref,0,1.8)**0.65
    normalized=np.clip(normalized/1.35,0,1)
    # Gate near silence and smooth attack/release for natural motion.
    gate=np.clip(np.max(result,axis=1)/0.001,0,1)[:,None]
    normalized*=gate
    smooth=np.zeros_like(normalized); prev=np.zeros(48,np.float32)
    smoothing=max(0,min(1,float(smoothing)))
    for i,v in enumerate(normalized):
        if i%500==0 and cancel(): raise InterruptedError('Analysis cancelled')
        weight=np.where(v>prev,1-.76*smoothing,1-1.56*smoothing)
        weight=np.clip(weight,.04,1); prev=prev+(v-prev)*weight; smooth[i]=prev
    progress(1,'Analysis ready')
    return smooth,len(x)/sr


def background(path,w,h,fit):
    base=Image.new('RGBA',(w,h),(12,15,27,255))
    if path is None:
        return base.convert('RGB')
    with Image.open(path) as source:
        im=ImageOps.exif_transpose(source).convert('RGBA')
    if fit=='Fit entire image':
        im=ImageOps.contain(im,(w,h),Image.Resampling.LANCZOS); base.alpha_composite(im,((w-im.width)//2,(h-im.height)//2))
    else: base.alpha_composite(ImageOps.fit(im,(w,h),method=Image.Resampling.LANCZOS))
    return base.convert('RGB')


def file_stamp(path):
    info = Path(path).stat()
    return info.st_size, info.st_mtime_ns


def rgba(c,a): return (*ImageColor.getcolor(c,'RGB'),max(0,min(255,round(a*255))))


def frame(bg,values,s:Settings,t=0):
    w,h=bg.size; opacity=float(s.opacity)
    if opacity<=0: return bg.copy()
    r=h*s.radius; cx=int(w*s.x); cy=int(h*s.y); bass=float(np.mean(values[:10]))
    radius=r*(1+s.pulse*bass); amplitude=r*.38*s.response
    margin=max(14,h*.025)
    if s.particles: margin=max(margin,8+h*.05)
    extent=math.ceil(radius+amplitude+margin); side=extent*2+2; aa=2
    tile=Image.new('RGBA',(side*aa,side*aa)); d=ImageDraw.Draw(tile); center=(side*aa/2,side*aa/2)
    # Mirror logarithmic frequencies about the vertical axis, low bass at top.
    v=np.r_[values,values[::-1]]; n=len(v); angles=np.linspace(-math.pi/2,1.5*math.pi,n,endpoint=False)
    # soften contour spatially without obscuring transients
    v=(np.roll(v,1)*.18+v*.64+np.roll(v,-1)*.18)
    def point(a,rr):return (center[0]+math.cos(a)*rr*aa,center[1]+math.sin(a)*rr*aa)
    def circle(rr,fill,width):
        rr*=aa; d.ellipse((center[0]-rr,center[1]-rr,center[0]+rr,center[1]+rr),outline=fill,width=max(1,int(width*aa)))
    line=max(.65,s.thickness*h/1080)
    circle(radius,rgba(s.primary,opacity*.48),line*.9)
    if s.style in ('Ribbon + bars','Radial bars'):
        for a,val in zip(angles,v):
            end=radius+max(1,amplitude*float(val)); d.line([point(a,radius),point(a,end)],fill=rgba(s.primary,opacity*(.55+.45*float(val))),width=max(1,int(line*aa)))
    if s.style in ('Ribbon + bars','Smooth ribbon'):
        points=[point(a,radius+amplitude*float(val)) for a,val in zip(angles,v)]
        d.line(points+[points[0]],fill=rgba(s.secondary,opacity*.88),width=max(1,int(line*aa)),joint='curve')
    if s.particles:
        for j in range(20):
            a=j*2.399963+t*.085; rr=radius+amplitude+4+(j%5)*h*.007 + math.sin(t*.7+j)*h*.004
            px,py=point(a,rr); q=max(1,aa*h*.0008); d.ellipse((px-q,py-q,px+q,py+q),fill=rgba(s.primary,opacity*.22*(.4+bass)))
    tile=tile.resize((side,side),Image.Resampling.LANCZOS)
    if s.glow>0:
        glow=tile.filter(ImageFilter.GaussianBlur(radius=max(2,h*.0045)))
        # opacity scales both core and glow; no opaque disc or dimmed background
        glow.putalpha(glow.getchannel('A').point(lambda a:int(a*s.glow*.9)))
        glow.alpha_composite(tile); tile=glow
    out=bg.copy(); out.paste(tile,(cx-extent-1,cy-extent-1),tile); return out


def render(audio,art,output,s:Settings,analysis=None,limit=None,progress=lambda *a:None,cancel=lambda:False):
    output=Path(output)
    if output.suffix.lower() != '.mp4': raise ValueError('Choose an MP4 output file.')
    if output.resolve()==Path(audio).resolve() or (art is not None and output.resolve()==Path(art).resolve()):
        raise ValueError('Choose an output path different from your source files.')
    if cancel(): raise InterruptedError('Export cancelled')
    executable=ffmpeg()
    stamp=file_stamp(audio)
    data,duration=analysis if analysis is not None else analyze(audio,s.fps,progress,s.smoothing,cancel)
    if file_stamp(audio)!=stamp: raise ValueError('Audio changed during analysis. Export again.')
    if limit is not None: duration=min(duration,limit)
    count=min(len(data),math.ceil(duration*s.fps)); bg=background(art,s.width,s.height,s.fit)
    with tempfile.NamedTemporaryFile(dir=output.parent,suffix='.partial.mp4',delete=False) as partial:
        temp=Path(partial.name)
    cmd=[executable,'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{s.width}x{s.height}','-r',str(s.fps),'-i','-','-i',str(audio),'-map','0:v:0','-map','1:a:0','-c:v','libx264','-preset','veryfast','-crf','19','-pix_fmt','yuv420p','-c:a','aac','-b:a','320k','-movflags','+faststart','-t',f'{duration:.6f}',str(temp)]
    try:
        with tempfile.TemporaryFile() as errors:
            p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=errors,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            finished = threading.Event()

            def cancel_encoder():
                # The frame writer can block while FFmpeg consumes its pipe.
                while not finished.wait(.1):
                    if cancel():
                        with suppress(OSError):
                            if p.poll() is None:
                                p.kill()
                        return

            monitor = threading.Thread(target=cancel_encoder, daemon=True)
            try:
                monitor.start()
                for i in range(count):
                    if cancel(): raise InterruptedError('Export cancelled')
                    p.stdin.write(frame(bg,data[i],s,i/s.fps).tobytes())
                    if i%10==0: progress(i/count,f'Rendering {i/s.fps:.1f} / {duration:.1f} s')
                p.stdin.close()
                while p.poll() is None:
                    if cancel(): raise InterruptedError('Export cancelled')
                    time.sleep(.05)
                errors.seek(0); err=errors.read().decode(errors='replace')
                if p.returncode: raise RuntimeError(err or f'FFmpeg exited {p.returncode}')
                if cancel(): raise InterruptedError('Export cancelled')
                if file_stamp(audio)!=stamp: raise ValueError('Audio changed during export. Export again.')
                os.replace(temp,output); progress(1,'Export complete')
            except BaseException as exc:
                if p.poll() is None: p.kill()
                p.wait()
                with suppress(OSError): p.stdin.close()
                if cancel():
                    raise InterruptedError('Export cancelled') from exc
                if isinstance(exc, BrokenPipeError):
                    errors.seek(0); raise RuntimeError(errors.read().decode(errors='replace') or 'FFmpeg closed its input') from exc
                raise
            finally:
                finished.set()
                if monitor.ident is not None:
                    monitor.join()
    finally:
        temp.unlink(missing_ok=True)


def build_studio(parent, audio=None, art=None, preset=None):
    import tkinter as tk
    from tkinter import ttk,filedialog,colorchooser,messagebox
    from PIL import ImageTk
    from moonstem import DEFAULT_PRESET, TEMPLATE_DIR, read_json
    root = parent.winfo_toplevel()
    templates = {path.stem: path for path in sorted(TEMPLATE_DIR.glob('*.json'))}
    s=Settings.from_preset(read_json(preset or DEFAULT_PRESET)); state={'audio':None,'art':None,'analysis':None,'busy':False,'playing':False,'cancel':False,'closing':False,'bg':None,'photo':None,'last':0,'applying_preset':False}; q=queue.Queue(); vars={}
    main=ttk.Frame(parent,padding=12); main.pack(fill='both',expand=True)
    sidebar_host=ttk.Frame(main); sidebar_host.pack(side='left',fill='y')
    settings_canvas=tk.Canvas(sidebar_host,bg='#1b2130',highlightthickness=0,width=350)
    scrollbar=ttk.Scrollbar(sidebar_host,orient='vertical',command=settings_canvas.yview)
    settings_canvas.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side='right',fill='y');settings_canvas.pack(side='left',fill='y',expand=True)
    sidebar=ttk.Frame(settings_canvas,padding=12)
    window=settings_canvas.create_window((0,0),window=sidebar,anchor='nw')
    sidebar.bind('<Configure>',lambda _:settings_canvas.configure(scrollregion=settings_canvas.bbox('all')))
    settings_canvas.bind('<Configure>',lambda event:settings_canvas.itemconfigure(window,width=event.width))
    def scroll_settings(event):
        pointer=root.winfo_containing(event.x_root,event.y_root)
        if pointer and str(pointer).startswith(str(sidebar_host)):
            direction = -1 if event.num == 4 else 1 if event.num == 5 else -1 if event.delta > 0 else 1
            settings_canvas.yview_scroll(direction,'units')
    root.bind_all('<MouseWheel>',scroll_settings)
    root.bind_all('<Button-4>',scroll_settings);root.bind_all('<Button-5>',scroll_settings)
    right=ttk.Frame(main,padding=12); right.pack(side='left',fill='both',expand=True)
    ttk.Label(sidebar,text='Circular spectrum',style='Section.TLabel').pack(anchor='w',pady=(0,12))
    audio_label=ttk.Label(sidebar,text='No audio',wraplength=275); art_label=ttk.Label(sidebar,text='No artwork',wraplength=275)
    def pick_audio(path=None):
        p=str(path) if path else filedialog.askopenfilename(parent=root, filetypes=[('Audio','*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus'),('All files','*')]);
        if not p:return
        if state['busy'] or state['closing']:return
        state.update(audio=p,analysis=None,playing=False,busy=True,cancel=False); audio_label.configure(text=Path(p).name); status.set('Analyzing audio…'); progress['value']=0; update_buttons()
        fps=int(vars['fps'].get()); smoothing=s.smoothing
        def worker():
            try:
                stamp=file_stamp(p)
                data=analyze(p,fps,lambda x,m:q.put(('progress',x,m)),smoothing,lambda:state['cancel'])
                if stamp!=file_stamp(p):raise ValueError('Audio changed during analysis. Choose it again.')
                q.put(('analysis',data,fps,smoothing,stamp))
            except InterruptedError:q.put(('cancelled',))
            except Exception as e:q.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()
    def pick_art(path=None):
        p=str(path) if path else filedialog.askopenfilename(parent=root, filetypes=[('Images','*.png *.jpg *.jpeg *.webp *.bmp'),('All files','*')]);
        if p:state['art']=p; state['bg']=None; art_label.configure(text=Path(p).name); refresh(); update_buttons()
    ab=ttk.Button(sidebar,text='Choose audio…',command=pick_audio); ab.pack(fill='x'); audio_label.pack(anchor='w',pady=(2,7)); ib=ttk.Button(sidebar,text='Choose artwork…',command=pick_art); ib.pack(fill='x'); art_label.pack(anchor='w',pady=(2,10))
    def settings():
        d=asdict(s)
        for k,v in vars.items(): d[k]=v.get()
        d['fps']=int(d['fps']); d['width'],d['height']=map(int,res.get().split('×')); return Settings(**d)
    def change(*_): state['bg']=None; refresh()
    def combo(label,key,options):
        row=ttk.Frame(sidebar); row.pack(fill='x',pady=2); ttk.Label(row,text=label).pack(side='left'); v=tk.StringVar(value=str(getattr(s,key))); vars[key]=v; c=ttk.Combobox(row,textvariable=v,values=options,width=17,state='readonly'); c.pack(side='right'); c.bind('<<ComboboxSelected>>',change); return c
    template_row = ttk.Frame(sidebar)
    template_row.pack(fill='x', pady=(2, 8))
    ttk.Label(template_row, text='Template').pack(side='left')
    s.template = s.template or (s.palette if s.palette in templates else None)
    template_name = tk.StringVar(value=s.template or 'Custom')
    template_control = ttk.Combobox(template_row, textvariable=template_name, values=list(templates), width=17, state='readonly')
    template_control.pack(side='right')
    combo('Style','style',['Ribbon + bars','Radial bars','Smooth ribbon']); palette=combo('Palette','palette',list(PALETTES)+['Custom'])
    vars['primary']=tk.StringVar(value=s.primary); vars['secondary']=tk.StringVar(value=s.secondary)
    def apply_palette(*_):
        name=vars['palette'].get()
        if name in PALETTES: vars['primary'].set(PALETTES[name][0]);vars['secondary'].set(PALETTES[name][1]); refresh()
    palette.bind('<<ComboboxSelected>>',apply_palette)
    r=ttk.Frame(sidebar); r.pack(fill='x',pady=3)
    def custom(key):
        c=colorchooser.askcolor(vars[key].get(),parent=root)[1]
        if c:vars[key].set(c);vars['palette'].set('Custom');refresh()
    for key in ('primary','secondary'):ttk.Button(r,text=key.title()+' color',command=lambda k=key:custom(k)).pack(side='left',fill='x',expand=True,padx=2)
    def slider(label,key,lo,hi):
        r=ttk.Frame(sidebar);r.pack(fill='x',pady=2); ttk.Label(r,text=label,width=13).pack(side='left');v=tk.DoubleVar(value=getattr(s,key));vars[key]=v; val=ttk.Label(r,width=8);val.pack(side='right');
        precision = 5 if key == 'radius' else 2
        def moved(*_):val.configure(text=f'{v.get():.{precision}f}');refresh()
        ttk.Scale(r,from_=lo,to=hi,variable=v,length=130).pack(side='right',fill='x',expand=True);val.configure(text=f'{v.get():.{precision}f}');v.trace_add('write',moved)
    for args in [('Opacity','opacity',0,1),('Glow','glow',0,1),('Radius','radius',.06,.28),('Position X','x',.08,.92),('Position Y','y',.10,.90),('Reactivity','response',0,1.5),('Line width','thickness',.6,4),('Bass pulse','pulse',0,.35)]:slider(*args)
    vars['particles']=tk.BooleanVar(value=s.particles);ttk.Checkbutton(sidebar,text='Orbiting particles',variable=vars['particles'],command=lambda:refresh()).pack(anchor='w',pady=4)
    combo('Image fit','fit',['Crop to fill','Fit entire image']);fps_control=combo('Frame rate','fps',['24','30','60']);res=tk.StringVar(value=f'{s.width}×{s.height}'); row=ttk.Frame(sidebar);row.pack(fill='x',pady=2);ttk.Label(row,text='Resolution').pack(side='left');res_control=ttk.Combobox(row,textvariable=res,values=['1280×720','1920×1080','2560×1440','3840×2160'],state='readonly',width=17);res_control.pack(side='right');res_control.bind('<<ComboboxSelected>>',change)
    def fps_changed(*_):
        if state['audio'] and not state['busy']:pick_audio(state['audio'])
        else:change()
    fps_control.bind('<<ComboboxSelected>>',fps_changed)
    ttk.Label(right,text='Preview',style='Title.TLabel').pack(anchor='w'); canvas=tk.Canvas(right,bg='#0d101c',highlightthickness=0,height=365);canvas.pack(fill='both',expand=True,pady=10)
    scrub=tk.DoubleVar(value=0); time_label=ttk.Label(right,text='00:00'); time_label.pack(anchor='e'); bar=ttk.Scale(right,from_=0,to=1,variable=scrub,command=lambda _:refresh());bar.pack(fill='x')
    controls=ttk.Frame(right); controls.pack(fill='x',pady=8)
    def play():state['playing']=not state['playing']; pb.configure(text='Pause preview' if state['playing'] else 'Play preview');state['last']=time.monotonic()
    pb=ttk.Button(controls,text='Play preview',command=play);pb.pack(side='left');ttk.Label(controls,text='Silent preview • Click to position').pack(side='left',padx=8)
    def refresh():
        if state['applying_preset']:
            return
        try:
            current=settings();W=max(1,canvas.winfo_width());H=max(1,canvas.winfo_height());aspect=current.width/current.height
            pw=max(1,min(W,int(H*aspect)));ph=max(1,min(H,int(pw/aspect)));key=(state['art'],pw,ph,current.fit,file_stamp(state['art']) if state['art'] else None)
            if state['bg'] is None or state['bg'][0]!=key:state['bg']=(key,background(state['art'],pw,ph,current.fit))
            t=scrub.get(); a=state['analysis']; v=a[0][min(int(t*state['analysis_fps']),len(a[0])-1)] if a else np.linspace(.7,.1,48)*(.75+.25*np.sin(np.arange(48)))
            image=frame(state['bg'][1],v,current,t);state['photo']=ImageTk.PhotoImage(image);canvas.delete('all');canvas.create_image(W/2,H/2,image=state['photo']);time_label.configure(text=f'{int(t)//60:02}:{int(t)%60:02}')
        except Exception as e:status.set(str(e))
    def position(event):
        if not state['bg']:return
        _,pw,ph,*_=state['bg'][0]; W=canvas.winfo_width(); H=canvas.winfo_height();vars['x'].set(max(.08,min(.92,(event.x-(W-pw)/2)/pw)));vars['y'].set(max(.10,min(.90,(event.y-(H-ph)/2)/ph)));refresh()
    canvas.bind('<Button-1>',position);canvas.bind('<Configure>',lambda _:refresh())
    status=tk.StringVar(value='Choose audio. Artwork optional.');ttk.Label(right,textvariable=status,wraplength=640).pack(anchor='w',pady=4);progress=ttk.Progressbar(right,maximum=100);progress.pack(fill='x',pady=4)
    def export():
        if state['closing'] or state['busy']:return
        p=filedialog.asksaveasfilename(parent=root, defaultextension='.mp4',filetypes=[('MP4 video','*.mp4')],initialfile=Path(state['audio']).stem+'.mp4')
        if not p:return
        current=settings();audio=state['audio'];art=state['art']
        try:stamp=file_stamp(audio)
        except OSError as e:messagebox.showerror('Visualizer',str(e));return
        a=state['analysis'] if state.get('analysis_fps')==current.fps and state.get('analysis_smoothing')==current.smoothing and state.get('analysis_stamp')==stamp else None
        state.update(busy=True,cancel=False,playing=False);update_buttons();progress['value']=0;status.set('Preparing export…')
        def worker():
            try:
                cached_analysis = a if file_stamp(audio) == stamp else None
                render(audio, art, p, current, cached_analysis,
                       progress=lambda x,m:q.put(('progress',x,m)), cancel=lambda:state['cancel'])
                q.put(('done',p))
            except InterruptedError:q.put(('cancelled',))
            except Exception as e:q.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()
    def save_preset():
        from moonstem import write_json
        p=filedialog.asksaveasfilename(parent=root, defaultextension='.json',filetypes=[('Visualizer preset','*.json')],initialdir=str(Path(preset).parent) if preset else None,initialfile=Path(preset).name if preset else 'visualizer.json');
        if p:
            try:write_json(Path(p),asdict(settings()))
            except Exception as e:messagebox.showerror('Preset',str(e))
    def apply_preset(path, name=None):
        nonlocal s
        try:
            new = Settings.from_preset(read_json(path))
            new.template = name or new.template or (new.palette if new.palette in templates else None)
            s = new
            state['applying_preset'] = True
            try:
                for key, variable in vars.items():
                    variable.set(getattr(s, key))
                res.set(f'{s.width}×{s.height}')
                template_name.set(s.template or 'Custom')
            finally:
                state['applying_preset'] = False
            change()
            if state['audio'] and (state.get('analysis_smoothing') != s.smoothing or state.get('analysis_fps') != s.fps):
                pick_audio(state['audio'])
        except Exception as e:messagebox.showerror('Preset',str(e))

    def select_template(*_):
        name = template_name.get()
        if not state['busy'] and name in templates:
            apply_preset(templates[name], name)

    template_control.bind('<<ComboboxSelected>>', select_template)

    def load_preset():
        if state['busy']:return
        p=filedialog.askopenfilename(parent=root, filetypes=[('Visualizer preset','*.json')]);
        if p:
            apply_preset(p)
    def cancel_job():
        state['cancel']=True;status.set('Cancelling…');update_buttons()
    bottom=ttk.Frame(right);bottom.pack(fill='x',pady=8);load_button=ttk.Button(bottom,text='Load preset',command=load_preset);load_button.pack(side='left');ttk.Button(bottom,text='Save preset',command=save_preset).pack(side='left',padx=5);eb=ttk.Button(bottom,text='Export MP4',style='Accent.TButton',command=export);eb.pack(side='right');cb=ttk.Button(bottom,text='Cancel',command=cancel_job);cb.pack(side='right',padx=5)
    def update_buttons():
        eb.configure(state='normal' if state['analysis'] and not state['busy'] else 'disabled');ab.configure(state='disabled' if state['busy'] else 'normal');ib.configure(state='disabled' if state['busy'] else 'normal');load_button.configure(state='disabled' if state['busy'] else 'normal');fps_control.configure(state='disabled' if state['busy'] else 'readonly');cb.configure(state='normal' if state['busy'] and not state['cancel'] else 'disabled');pb.configure(state='normal' if state['analysis'] and not state['busy'] else 'disabled');pb.configure(text='Pause preview' if state['playing'] else 'Play preview')
        template_control.configure(state='disabled' if state['busy'] else 'readonly')
    tick_timer = None

    def tick():
        nonlocal tick_timer
        tick_timer = None
        while not q.empty():
            m=q.get_nowait();kind=m[0]
            if state['closing'] and kind in ('analysis','done','error','cancelled'):
                state['busy'] = False
                return
            if kind=='progress':progress['value']=m[1]*100;status.set(m[2])
            elif kind=='analysis':state.update(analysis=m[1],analysis_fps=m[2],analysis_smoothing=m[3],analysis_stamp=m[4],busy=False);bar.configure(to=m[1][1]);scrub.set(0);refresh();update_buttons()
            elif kind=='done':state['busy']=False;status.set('Saved '+m[1]);update_buttons();messagebox.showinfo('Export complete',m[1])
            elif kind=='error':state['busy']=False;status.set(m[1]);update_buttons();messagebox.showerror('Visualizer',m[1])
            elif kind=='cancelled':state['busy']=False;status.set('Task cancelled');update_buttons()
        if state['playing'] and state['analysis']:
            now=time.monotonic();t=scrub.get()+now-state['last'];state['last']=now;scrub.set(t%state['analysis'][1]);refresh()
        tick_timer = root.after(45,tick)

    def cancel_tick(event):
        nonlocal tick_timer
        if event.widget is root and tick_timer is not None:
            root.after_cancel(tick_timer)
            tick_timer = None
    update_buttons()
    if art:pick_art(art)
    if audio:pick_audio(audio)
    def cancel_for_close():
        state['closing'] = True
        state['playing'] = False
        if state['busy']:
            cancel_job()

    root.bind("<Destroy>", cancel_tick, add="+")
    tick_timer = root.after(50, tick)
    return lambda: state['busy'], cancel_for_close


def render_static(audio, art, output, s, limit=None, cancel=lambda:False):
    output = Path(output)
    if output.suffix.lower() != '.mp4':
        raise ValueError('Choose an MP4 output file.')
    if output.resolve() == Path(audio).resolve() or (art is not None and output.resolve() == Path(art).resolve()):
        raise ValueError('Choose an output path different from your source files.')
    # Older FFmpeg versions can encode extra video frames with -shortest alone.
    sample_rate = 24000
    stamp = file_stamp(audio)
    duration = len(decode_mono(audio, sample_rate, cancel)) / sample_rate
    if file_stamp(audio) != stamp:
        raise ValueError('Audio changed during analysis. Export again.')
    if limit is not None:
        duration = min(duration, limit)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        image = Path(temp) / 'background.png'
        movie = Path(temp) / 'video.mp4'
        background(art, s.width, s.height, s.fit).save(image)
        cmd = ['-hide_banner', '-loglevel', 'error', '-loop', '1', '-framerate', str(s.fps),
               '-i', str(image), '-i', str(audio), '-map', '0:v:0', '-map', '1:a:0',
               '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p',
               '-c:a', 'aac', '-b:a', '320k', '-movflags', '+faststart', '-shortest',
               '-t', f'{duration:.6f}']
        run_ffmpeg([*cmd, str(movie)], cancel)
        if cancel(): raise InterruptedError('Export cancelled')
        if file_stamp(audio) != stamp:
            raise ValueError('Audio changed during export. Export again.')
        movie.replace(output)
