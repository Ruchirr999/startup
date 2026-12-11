const katex=require('katex');let input='';
process.stdin.on('data',d=>input+=d);
process.stdin.on('end',()=>{let entries=JSON.parse(input);console.log(JSON.stringify(entries.map(e=>{
try {
 if (/\\(?:href|url|includegraphics|html\w*|def|gdef|newcommand|renewcommand)\b/.test(e.latex)) throw Error('External content, HTML and macro definitions are not allowed');
 return {...e,status:'renderable',mathml:katex.renderToString(e.latex,{throwOnError:true,strict:'error',trust:false,output:'mathml',displayMode:true,maxExpand:100,maxSize:20})};
}catch(err){return {...e,status:'invalid',error:String(err.message)}}
})));});
