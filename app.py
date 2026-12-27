import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, jsonify, request, send_file, render_template_string

from converter import convert_pdf, OCR_OK

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024

PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PDF → EPUB</title>
<style>
:root{color-scheme:light dark;--bg:#f6f5f1;--card:#fff;--ink:#1d1d1b;--mut:#6b6b66;--acc:#2f5d50;--line:#d9d7cf}
@media(prefers-color-scheme:dark){:root{--bg:#161614;--card:#1f1f1c;--ink:#ecebe5;--mut:#9a9990;--acc:#6fb09a;--line:#363632}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;padding:24px}
main{width:100%;max-width:560px}h1{font-size:1.6rem;margin:0 0 4px}p.sub{color:var(--mut);margin:0 0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px}
#drop{border:2px dashed var(--line);border-radius:12px;padding:36px 16px;text-align:center;cursor:pointer;transition:.15s}
#drop.over,#drop:hover{border-color:var(--acc);background:color-mix(in srgb,var(--acc) 8%,transparent)}
#drop b{display:block;font-size:1.05rem}#drop span{color:var(--mut);font-size:.9rem}
.row{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:16px}label{font-size:.85rem;color:var(--mut);display:block}
input[type=text],select{width:100%;padding:9px 10px;margin-top:4px;border:1px solid var(--line);border-radius:8px;background:transparent;color:inherit;font:inherit}
button{margin-top:18px;width:100%;padding:12px;border:0;border-radius:10px;background:var(--acc);color:#fff;font:inherit;font-weight:600;cursor:pointer}
button:disabled{opacity:.5;cursor:default}
#msg{margin-top:14px;font-size:.92rem}#msg.err{color:#c0392b}#msg a{color:var(--acc);font-weight:600}
#bar{display:none;margin-top:16px;height:10px;border-radius:99px;background:var(--line);overflow:hidden}
#bar div{height:100%;width:0;background:var(--acc);transition:width .3s}
#file{margin-top:12px;font-size:.9rem;color:var(--mut);text-align:center}
</style></head><body><main>
<h1>PDF → EPUB</h1><p class="sub">Convierte cualquier PDF en un libro electrónico. Todo se procesa en tu equipo.</p>
<div class="card">
<div id="drop"><b>Arrastra un PDF aquí</b><span>o haz clic para elegirlo</span></div>
<input id="inp" type="file" accept="application/pdf,.pdf" hidden>
<div id="file"></div>
<div class="row">
<div><label>Título (opcional)<input type="text" id="title"></label></div>
<div><label>Autor (opcional)<input type="text" id="author"></label></div>
</div>
<div class="row"><div><label>Idioma del documento (OCR)
<select id="lang"><option value="spa+eng">Español + inglés</option><option value="spa">Español</option>
<option value="eng">Inglés</option><option value="fra">Francés</option><option value="deu">Alemán</option>
<option value="ita">Italiano</option><option value="por">Portugués</option><option value="cat">Catalán</option></select></label></div>
<div><label>Modo
<select id="mode">
<option value="auto">Automático (detecta escaneados)</option>
<option value="text">Texto reflowable (sin OCR)</option>
<option value="ocr" {{ '' if ocr else 'disabled' }}>Forzar OCR{{ '' if ocr else ' (instala Tesseract)' }}</option>
<option value="images">Páginas como imágenes</option>
</select></label></div></div>
<button id="go" disabled>Convertir</button>
<div id="bar" role="progressbar" aria-label="Progreso de la conversión" aria-valuemin="0" aria-valuemax="100"><div></div></div>
<div id="msg" aria-live="polite"></div>
</div></main>
<script>
const $=id=>document.getElementById(id);let file=null;
const set=f=>{if(!f||!/\\.pdf$/i.test(f.name)){$('msg').className='err';$('msg').textContent='Elige un archivo PDF.';return}
file=f;$('file').textContent=f.name+' ('+(f.size/1048576).toFixed(1)+' MB)';$('go').disabled=false;$('msg').textContent=''};
$('drop').onclick=()=>$('inp').click();$('inp').onchange=e=>set(e.target.files[0]);
['dragover','dragenter'].forEach(t=>$('drop').addEventListener(t,e=>{e.preventDefault();$('drop').classList.add('over')}));
['dragleave','drop'].forEach(t=>$('drop').addEventListener(t,e=>{e.preventDefault();$('drop').classList.remove('over')}));
$('drop').addEventListener('drop',e=>set(e.dataTransfer.files[0]));
$('go').onclick=async()=>{
 const fd=new FormData();fd.append('file',file);fd.append('title',$('title').value);fd.append('author',$('author').value);fd.append('mode',$('mode').value);fd.append('lang',$('lang').value);
 $('go').disabled=true;$('msg').className='';$('msg').textContent='Subiendo archivo…';show(0);
 try{const r=await fetch('/convert',{method:'POST',body:fd});const j=await r.json();
  if(!r.ok)throw new Error(j.error||'Error');
  const res=await wait(j.id);
  $('msg').innerHTML='Listo: '+res.pages+' páginas, '+res.chapters+' capítulos. <a href="/download/'+j.id+'" download>Descargar EPUB</a>'+(res.notes.length?'<br><small>'+res.notes.join('<br>')+'</small>':'');
 }catch(e){$('msg').className='err';$('msg').textContent=e.message}
 $('bar').style.display='none';$('go').disabled=false};
function show(p){$('bar').style.display='block';$('bar').firstElementChild.style.width=p+'%';$('bar').setAttribute('aria-valuenow',p)}
async function wait(id){
 for(;;){const r=await fetch('/status/'+id);const s=await r.json();
  if(!r.ok||s.state==='error')throw new Error(s.error||'Error');
  if(s.state==='done')return s.result;
  show(s.progress);$('msg').textContent=s.message+' ('+s.progress+'%)';
  await new Promise(ok=>setTimeout(ok,500))}
}
</script></body></html>"""

OUT = Path(tempfile.mkdtemp(prefix="pdf2epub-"))
JOBS = {}
# Un solo hilo: PyMuPDF no admite conversiones simultáneas
WORKER = ThreadPoolExecutor(max_workers=1)


def run_job(job, pdf, epub, options):
    state = JOBS[job]

    def progress(fraction, message):
        state.update(state="running", progress=round(fraction * 100), message=message)

    try:
        info = convert_pdf(str(pdf), str(epub), progress=progress, **options)
        state.update(state="done", progress=100, message="Listo", result=info)
    except Exception as e:
        state.update(state="error", error=f"No se pudo convertir: {e}")
    finally:
        pdf.unlink(missing_ok=True)


@app.get("/")
def index():
    return render_template_string(PAGE, ocr=OCR_OK)


@app.post("/convert")
def convert():
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".pdf"):
        return jsonify(error="Sube un archivo PDF."), 400
    stem = re.sub(r"[^\w\-. ]", "_", Path(f.filename).stem)[:80] or "libro"
    job = os.urandom(6).hex()
    pdf = OUT / f"{job}.pdf"
    epub = OUT / f"{job}__{stem}.epub"
    f.save(pdf)
    options = {"mode": request.form.get("mode", "auto"), "title": request.form.get("title"),
               "author": request.form.get("author"), "lang": request.form.get("lang", "spa+eng")}
    JOBS[job] = {"state": "queued", "progress": 0, "message": "En cola…"}
    WORKER.submit(run_job, job, pdf, epub, options)
    return jsonify(id=job), 202


@app.get("/status/<job>")
def status(job):
    if job not in JOBS:
        return jsonify(error="Conversión no encontrada. Vuelve a subir el archivo."), 404
    return jsonify(JOBS[job])


@app.get("/download/<job>")
def download(job):
    if not re.fullmatch(r"[0-9a-f]{12}", job):
        return "no encontrado", 404
    match = next(OUT.glob(f"{job}__*.epub"), None)
    if not match:
        return "no encontrado", 404
    return send_file(match, as_attachment=True, download_name=match.name.split("__", 1)[1],
                     mimetype="application/epub+zip")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5057)
