#include <Arduino.h>
#include <SPI.h>
uint32_t g_ms = 100000; SPIClass SPI;
#include <LovyanGFX.hpp>
#include "ui/ScreenRenderer.h"
#include "ui/CoverArt.h"
#include <chrono>
#include <vector>
static LGFX_Sprite canvas, vinyl, bg, qr; static char qrs[180]="";
static std::string outdir; static CoverArt cover; static ScreenRenderer::CoverStage stage;
static void save(const char*n){ std::string p=outdir+"/"+n+".ppm"; FILE*f=fopen(p.c_str(),"wb"); fprintf(f,"P6 240 240 255\n");
 const uint16_t*b=(const uint16_t*)canvas.getBuffer(); for(int i=0;i<57600;i++){uint16_t v=__builtin_bswap16(b[i]);uint8_t c[3]={(uint8_t)((v>>11)*255/31),(uint8_t)(((v>>5)&63)*255/63),(uint8_t)((v&31)*255/31)};fwrite(c,1,3,f);} fclose(f);}
static void clr(){canvas.clearClipRect();canvas.setTextDatum(textdatum_t::middle_center);canvas.fillScreen(HallmarkTheme::BG_PRIMARY);}
#include "scenes.h"
// Порівняння швидкості малювання: на комп'ютері важливі не мілісекунди, а хто за кого швидший
template <typename F> static void bench(const char*name,F f){ using C=std::chrono::steady_clock; double best=1e9; for(int k=0;k<7;k++){auto a=C::now();for(int i=0;i<200;i++)f(i);best=std::min(best,std::chrono::duration<double,std::micro>(C::now()-a).count()/200);} printf("%-34s %8.1f us\n",name,best);}
static void benchmarks(AppState&s){ base(s); vinyl.setPivot(68,68); s.screen_mode=2; song(s,"sunset"); track(s,"Обійми","Океан Ельзи",224,146,99,122,31,88,184,108,102,true); strcpy(s.spotify.track_id,"sunset"); run(s,1500);
 bench("платівка: pushRotateZoom",[&](int i){vinyl.pushRotateZoom(&canvas,119.5f,82.0f,i*3.6f,1.0f,1.0f,(uint16_t)0);});
 bench("платівка: pushRotateZoomWithAA",[&](int i){vinyl.pushRotateZoomWithAA(&canvas,119.5f,82.0f,i*3.6f,1.0f,1.0f,(uint16_t)0);});
 bench("платівка: spinDisc",[&](int i){Gfx::spinDisc(canvas,(const uint16_t*)vinyl.getBuffer(),136,119.5f,82.0f,68.0f,i*3.6f);});
 bench("обкладинка в русі: spinDisc r=100",[&](int i){Gfx::spinDisc(canvas,cover.full(),240,119.5f,100.0f,100.0f,0);});
 float a=0; bench("кадр: платівка",[&](int){g_ms+=33;ScreenRenderer::drawSmartHub(canvas,vinyl,bg,s,a,g_ms,stage);});
 s.spotify_view=1; run(s,1500); bench("кадр: обкладинка",[&](int){g_ms+=33;ScreenRenderer::drawSmartHub(canvas,vinyl,bg,s,a,g_ms,stage);}); s.spotify_view=0;
 bench("кадр: клімат",[&](int){g_ms+=33;clr();ScreenRenderer::drawClimate(canvas,s);}); }
// Коротке кіно для README: обкладинка розкривається, лягає на платівку, платівка крутиться
static void film(AppState&s){ base(s); s.screen_mode=2; vinyl.setPivot(68,68); int n=0; char name[24];
 struct{const char*id,*title,*artist;int c[9];}list[]={{"sunset","Обійми","Океан Ельзи",{224,146,99,122,31,88,184,108,102}},{"paper","Плакала","KAZKA",{208,66,45,30,65,122,170,64,82}}};
 for(auto&x:list){ const int*c=x.c; song(s,x.id); track(s,x.title,x.artist,c[0],c[1],c[2],c[3],c[4],c[5],c[6],c[7],c[8],true); strcpy(s.spotify.track_id,x.id); run(s,1500);
  stage.introduce(g_ms); run(s,2300); for(int i=0;i<62;i++){run(s,66);snprintf(name,sizeof(name),"film_%03d",n++);save(name);} } }
int main(int c,char**v){ outdir=c>1?v[1]:"out"; canvas.setColorDepth(16);canvas.createSprite(240,240);vinyl.setColorDepth(16);vinyl.createSprite(136,136);bg.setColorDepth(16);bg.createSprite(240,240);qr.setColorDepth(16);
 AppState*sp=new AppState(); if(c>2&&!strcmp(v[2],"bench")) benchmarks(*sp); else if(c>2&&!strcmp(v[2],"film")) film(*sp); else scenes(*sp); printf("ok\n"); }
