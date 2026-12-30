const fs=require('node:fs')
const {createCanvas}=require('@napi-rs/canvas')
const canvas=createCanvas(1080,700)
const script=fs.readFileSync(__dirname+'/GL-Presets.html','utf8').split('<script>')[1].split('</script>')[0]
const api={}
new Function('document','window','location',script)({querySelector:()=>canvas},api,{hash:'#render'})
console.log(JSON.stringify(api.names))
const lines=require('node:readline').createInterface({input:process.stdin})
;(async()=>{
 for await(const line of lines){
  const [i,words,t]=JSON.parse(line)
  api.draw(i,words,t,1080,700,true)
  const data=Buffer.from(canvas.getContext('2d').getImageData(0,0,1080,700).data.buffer)
  const header=Buffer.alloc(4)
  header.writeUInt32BE(api.centers[i]-350)
  process.stdout.write(header)
  if(!process.stdout.write(data))await require('node:events').once(process.stdout,'drain')
 }
})()
