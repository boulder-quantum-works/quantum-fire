localhost = false;

if(window.location.href.includes("localhost") == true){
    localhost = true;
}

var soundFile, mic, fft;

var analyzer;
var numSamples = 1024;


lineArrayStack = [];
lineArray =[];

var converter = new showdown.Converter();
converter.setOption('literalMidWordUnderscores', true);
converter.setOption('tables', true);

var httpc = new XMLHttpRequest();
httpc.onreadystatechange = function() {
    if (this.readyState == 4 && this.status == 200) {
        firescroll = this.responseText;
        rawhtml = converter.makeHtml(firescroll);
        document.getElementById("scroll").innerHTML = rawhtml;
    }
};
httpc.open("GET", "load-file.php?filename=quantum-fire.md", true);
httpc.send();    

function setup() {

    let container = document.getElementById('p5-canvas-container');
    
    // Read its precise pixels directly from your CSS layout configurations
    let w = container.clientWidth;
    let h = container.clientHeight;
    
    // Initialize the canvas to those exact values
    let canvas = createCanvas(w, h);
    canvas.parent('p5-canvas-container');
    strokeWeight(2);  
    noFill();
    stroke(0);

  // set up various inputs. We'll toggle them when key "T" is pressed.
  mic = new p5.AudioIn();
  mic.start();

  fft = new p5.FFT();
  fft.setInput(mic);

  background(255);
  frameRate(25);
 
}


frameIndex= 0;
p = 0;
plast = 0;
gain = 1;
inLine = false;

function draw(){

  frameRate(25);
  
  // get a buffer of 1024 samples over time.
  spectrum = fft.analyze();
  nyquistFreq = sampleRate() / 2;
  binFreq = nyquistFreq / (spectrum.length);
  strokeWeight(5); 

  for (let index = 0; index < spectrum.length; index++) {
    //stroke(spectrum[i]);
        if(spectrum[index]< 4){
            stroke("#ffffff");        
        }
        else{
            stroke(255-spectrum[index]);        
        }
        point(frameIndex,height - 4*index);
  }

  p = 0;
  for(var index = 0;index < spectrum.length;index++){
      p += spectrum[index];
  }
  p /= spectrum.length;
  p *= gain*p;
  stroke(0);
  strokeWeight(5); 

  plast = p;
  
  strokeWeight(1); 
  textSize(25);
  fill("purple");
  color("purple");

  color("blue");
  fill("blue");

  strokeWeight(10); 
 
  if (mouseIsPressed === true) {
    line(mouseX, mouseY, pmouseX, pmouseY);
    inLine = true;
    var r  ={};
    r.x = mouseX;
    r.y = mouseY;
    lineArray.push(r);
  }
  else{
      if(inLine){
          lineArrayStack.push(lineArray);
          lineArray = [];
      }
      inLine = false;
  }
  
  strokeWeight(1); 
  fill(0);  
  kHz = Math.round(1000/binFreq); 
  for(var index = 1;index < height;index++){
      if(index%(kHz) == 0){
          line(width,height - 4*index,0,height - 4*index);
          text((index/kHz).toString() + " kHz",10,height - 4*index - 5);
      }
  }
  
  
   frameIndex++;
   if(frameIndex > width){
       if(localhost){
           post();
       }
       frameIndex = 0;
       //background(255);
   }
    stroke(0);

}


function keyPressed() {

    if(key == 's'){
        post();
    }

}

document.getElementById("postbutton").onclick = function(){
    post();
}

function post(){
            
    png64 = document.getElementById("defaultCanvas0").toDataURL("image/png");
    var timestamp = Math.round((new Date().getTime())/1000).toString();
    var httpc = new XMLHttpRequest();
    var url = "save-png.php";        
    httpc.open("POST", url, true);
    httpc.setRequestHeader("Content-Type", "application/x-www-form-urlencoded");
    httpc.send("data="+encodeURIComponent(png64.substring(22))+"&filename=quantum-fire-data-" + timestamp +  ".png");//send text to filesaver.php
     //location.reload(); 
     
    newfilename = "quantum-fire-data-" + timestamp +  ".png";
    
    var newbox = document.createElement("DIV");
    newbox.classList.add("imagebox");         
    
    var deletespan = document.createElement("SPAN");
    deletespan.innerHTML = "X";
    deletespan.classList.add("deletespan");
    deletespan.onclick = function(){
        //delete the parent div of the image
        //delete the file
        var filename = this.parentElement.getElementsByClassName("filelabel")[0].innerHTML; 
        var httpc = new XMLHttpRequest();
        var url = "delete-file.php";         
        httpc.open("POST", url, true);
        httpc.setRequestHeader("Content-Type", "application/x-www-form-urlencoded;charset=utf-8");
        httpc.send("filename=" + filename);//send text to deletefile.php
        this.parentElement.parentElement.removeChild(this.parentElement);
    }
    
    newbox.appendChild(deletespan);

    var newdiv = document.createElement("DIV");
    newdiv.innerHTML = newfilename;
    newdiv.className = "filelabel";
    newbox.appendChild(newdiv);

    var newimg = document.createElement("IMG");
    newimg.src = png64;
    newimg.classList.add("uploadimage");
    newimg.classList.add("button");
    newbox.appendChild(newimg);    


    document.getElementById("plots").insertBefore(newbox,document.getElementById("plots").getElementsByClassName("imagebox")[0]);
        
}


squares = [];
var httpc9 = new XMLHttpRequest();
    httpc9.onreadystatechange = function() {
    if (this.readyState == 4 && this.status == 200) {
        squares = JSON.parse(this.responseText);
        
        for(var index = squares.length - 1;index >= 0;index--) {
            
            if(squares[index].includes("quantum-fire-data")){
            
                var newbox = document.createElement("DIV");
                newbox.classList.add("imagebox");         
                
                var deletespan = document.createElement("SPAN");
                deletespan.innerHTML = "X";
                deletespan.classList.add("deletespan");
                deletespan.onclick = function(){
                    //delete the parent div of the image
                    //delete the file
                    var filename = this.parentElement.getElementsByClassName("filelabel")[0].innerHTML; 
                    var httpc = new XMLHttpRequest();
                    var url = "delete-file.php";         
                    httpc.open("POST", url, true);
                    httpc.setRequestHeader("Content-Type", "application/x-www-form-urlencoded;charset=utf-8");
                    httpc.send("filename=" + filename);//send text to deletefile.php
                    this.parentElement.parentElement.removeChild(this.parentElement);
                }
                
                newbox.appendChild(deletespan);
        
                var newdiv = document.createElement("DIV");
                newdiv.innerHTML = squares[index];
                newdiv.className = "filelabel";
                newbox.appendChild(newdiv);
            
                document.getElementById("plots").appendChild(newbox);
                var newimg = document.createElement("IMG");
                newimg.src = squares[index];
                newimg.classList.add("uploadimage");
                newimg.classList.add("button");
                newbox.appendChild(newimg);
                
            }
            
        }
    }
};
httpc9.open("GET", "list-files.php", true);
httpc9.send();