const fs=require('node:fs')
const {createCanvas,GlobalFonts}=require('@napi-rs/canvas')
const fonts='/usr/share/fonts/truetype/liberation/'
if(fs.existsSync(fonts)) GlobalFonts.loadFontsFromDir(fonts)
const canvas=createCanvas(1080,700)
const script=fs.readFileSync(__dirname+'/GL-Presets.html','utf8').split('<script>')[1].split('</script>')[0]
  .replace('",cursive','","Liberation Serif",serif')
const api={}
const empty=Buffer.alloc(1080*700*4)
new Function('document','window','location',script)({querySelector:()=>canvas},api,{hash:'#render'})
console.log(JSON.stringify(api.names))
const lines=require('node:readline').createInterface({input:process.stdin})
;(async()=>{
 for await(const line of lines){
  const [i,words,t]=JSON.parse(line)
  api.draw(i,words,t,1080,700,true)
  const ctx=canvas.getContext('2d')
  let data=Buffer.from(ctx.getImageData(0,0,1080,700).data.buffer)
  // A missing glyph family can leave a transparent band on minimal runners.
  const age=t-words[0].start
  if(age>.045 && t<words.at(-1).end-.02 && data.equals(empty)){
    console.error('Font fallback:',api.names[i],t)
    ctx.resetTransform()
    const line=words.filter(w=>w.start<=t).map(w=>w.text).join(' ')
    ctx.save()
    ctx.font='bold 106px "Liberation Sans", "DejaVu Sans", sans-serif'
    ctx.textAlign='center'
    ctx.textBaseline='middle'
    ctx.lineWidth=10
    ctx.strokeStyle='#151827'
    ctx.strokeText(line,540,350,900)
    ctx.fillStyle='#fff'
    ctx.fillText(line,540,350,900)
    ctx.restore()
    data=Buffer.from(ctx.getImageData(0,0,1080,700).data.buffer)
  }
  const header=Buffer.alloc(4)
  header.writeUInt32BE(api.centers[i]-350)
  process.stdout.write(header)
  if(!process.stdout.write(data))await require('node:events').once(process.stdout,'drain')
 }
})()
