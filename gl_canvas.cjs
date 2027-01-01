const fs = require('node:fs')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {createCanvas, GlobalFonts} = require('@napi-rs/canvas')

// Canvas does not reliably resolve browser-only font names on a headless runner.
// Register verified font files under explicit aliases; keep system fallbacks.
const faces = {
  B: ['Montserrat-Black.ttf', 'DejaVu Sans:style=Bold'],
  L: ['','Liberation Sans:style=Regular'],
  D: ['Anton-Regular.ttf','DejaVu Sans Condensed:style=Bold'],
  T: ['','Liberation Sans:style=Bold Italic'],
  W: ['','DejaVu Sans:style=Book'],
  S: ['','Liberation Serif:style=Bold'],
  I: ['PlayfairDisplay-Italic.ttf','Liberation Serif:style=Bold Italic'],
  H: ['GreatVibes-Regular.ttf','DejaVu Serif:style=Italic'],
  M: ['','Liberation Mono:style=Bold'],
}
const family = {}
for(const [key,[asset,pattern]] of Object.entries(faces)){
  const sources = []
  if(asset) sources.push(path.join(__dirname,'assets','fonts',asset))
  try { sources.push(execFileSync('fc-match',['-f','%{file}',pattern],{encoding:'utf8'}).trim()) } catch {}
  for(const file of sources){
    if(!file || !fs.existsSync(file)) continue
    try {
      if(GlobalFonts.registerFromPath(file,'GL '+key)){
        family[key] = '"GL '+key+'", "DejaVu Sans", "Noto Sans", sans-serif'
        break
      }
    }catch{}
  }
}
if(!family.B || !family.L) throw new Error('Missing working Latin fonts. Install fontconfig and DejaVu/Liberation fonts.')
console.error('GL font setup:',Object.keys(family).join(', '))
// Register symbol coverage explicitly if available.
for(const pattern of ['DejaVu Sans','Noto Sans Devanagari','Noto Sans Arabic','Noto Sans Symbols 2']){
  try { const file=execFileSync('fc-match',['-f','%{file}',pattern],{encoding:'utf8'}).trim()
    if(file) GlobalFonts.registerFromPath(file)
  } catch {}
}
const canvas=createCanvas(1080,700)
const script=fs.readFileSync(__dirname+'/GL-Presets.html','utf8').split('<script>')[1].split('</script>')[0]
const api={fontFamilies:family}
new Function('document','window','location',script)({querySelector:()=>canvas},api,{hash:'#render'})
console.log(JSON.stringify(api.names))
const lines=require('node:readline').createInterface({input:process.stdin})
;(async()=>{
 for await(const line of lines){
  const [i,words,t,opts={}] = JSON.parse(line)
  api.draw(i,words,t,1080,700,true,opts)
  const rgba=canvas.getContext('2d').getImageData(0,0,1080,700).data
  // Transmit the small caption rectangle rather than 3 MB of transparent pixels per frame.
  let left=1080,right=-1,top=700,bottom=-1
  for(let y=0;y<700;y++) for(let x=0;x<1080;x++){
    if(rgba[(y*1080+x)*4+3]>2){left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y)}
  }
  const header=Buffer.alloc(16)
  if(right<left){process.stdout.write(header);continue}
  const w=right-left+1,h=bottom-top+1
  const center=Math.round(1920*Math.max(.70,Math.min(.78,Number(opts.position)||.74)))
  header.writeUInt32BE(left,0);header.writeUInt32BE(center-350+top,4)
  header.writeUInt32BE(w,8);header.writeUInt32BE(h,12)
  process.stdout.write(header)
  const data=Buffer.alloc(w*h*4)
  for(let j=0;j<h;j++){
    const begin=((top+j)*1080+left)*4
    data.set(rgba.subarray(begin,begin+w*4),j*w*4)
  }
  if(!process.stdout.write(data)) await require('node:events').once(process.stdout,'drain')
 }
})().catch(err=>{console.error('Caption worker failed:',err.message);process.exitCode=1})
