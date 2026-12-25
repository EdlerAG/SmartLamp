#include <Arduino.h>
#include <SPI.h>
uint32_t g_ms = 100000; SPIClass SPI;
#include <LovyanGFX.hpp>
#include "ui/ScreenRenderer.h"
#include "ui/SongArt.h"
#include "ui/SongSwitch.h"
#include <chrono>
#include <vector>
static LGFX_Sprite canvas, vinyl, qr; static char qrs[180]="";
static std::string outdir; static SongArt art; static ScreenRenderer::CoverStage stage;
static void save(const char*n){ std::string p=outdir+"/"+n+".ppm"; FILE*f=fopen(p.c_str(),"wb"); fprintf(f,"P6 240 240 255\n");
 const uint16_t*b=(const uint16_t*)canvas.getBuffer(); for(int i=0;i<57600;i++){uint16_t v=__builtin_bswap16(b[i]);uint8_t c[3]={(uint8_t)((v>>11)*255/31),(uint8_t)(((v>>5)&63)*255/63),(uint8_t)((v&31)*255/31)};fwrite(c,1,3,f);} fclose(f);}
static void clr(){ScreenRenderer::Footer::forget(canvas.getBuffer());canvas.clearClipRect();canvas.setTextDatum(textdatum_t::middle_center);canvas.fillScreen(HallmarkTheme::BG_PRIMARY);}
#include "scenes.h"
// Порівняння швидкості малювання: на комп'ютері важливі не мілісекунди, а хто за кого швидший
template <typename F> static void bench(const char*name,F f){ using C=std::chrono::steady_clock; double best=1e9; for(int k=0;k<7;k++){auto a=C::now();for(int i=0;i<200;i++)f(i);best=std::min(best,std::chrono::duration<double,std::micro>(C::now()-a).count()/200);} printf("%-34s %8.1f us\n",name,best);}
static void benchmarks(AppState&s){ base(s); vinyl.setPivot(68,68); s.screen_mode=2; song(s,"sunset"); track(s,"Обійми","Океан Ельзи",224,146,99,122,31,88,184,108,102,true); strcpy(s.spotify.track_id,"sunset"); run(s,1500);
 bench("платівка: pushRotateZoom",[&](int i){vinyl.pushRotateZoom(&canvas,119.5f,82.0f,i*3.6f,1.0f,1.0f,(uint16_t)0);});
 bench("платівка: pushRotateZoomWithAA",[&](int i){vinyl.pushRotateZoomWithAA(&canvas,119.5f,82.0f,i*3.6f,1.0f,1.0f,(uint16_t)0);});
 bench("платівка: spinDisc",[&](int i){Gfx::spinDisc(canvas,(const uint16_t*)vinyl.getBuffer(),136,119.5f,82.0f,68.0f,i*3.6f);});
 bench("обкладинка в русі: spinDisc r=100",[&](int i){Gfx::spinDisc(canvas,art.full(),240,119.5f,100.0f,100.0f,0);});
 bench("обкладинка в русі: scaleDisc r=100",[&](int i){Gfx::scaleDisc(canvas,art.full(),240,119.5f,100.0f,100.0f);});
 float a=0; bench("кадр: платівка",[&](int){g_ms+=33;ScreenRenderer::drawSmartHub(canvas,vinyl,s,a,g_ms,stage);});
 bench("кадр: обкладинка розкривається",[&](int i){g_ms+=1;if(i%200==0){stage.intro_ms=0;stage.open=0;stage.step(g_ms,false,true);g_ms+=900;stage.step(g_ms,false,true);stage.introduce(g_ms+=1);}g_ms+=2;ScreenRenderer::drawSmartHub(canvas,vinyl,s,a,g_ms,stage);}); run(s,6000);
 static uint16_t line[240]; bench("вивід: рядки з поворотом 294",[&](int){for(int y=0;y<240;y++)Gfx::turnRow(line,(const uint16_t*)canvas.getBuffer(),y,0,240,0.4067f,-0.9135f,256);});
 const Gfx::Hole none{}; static ScreenRenderer::CoverAura aura; aura.prepare(ScreenRenderer::coverPaint(s,g_ms).goal,g_ms,false); aura.draw(canvas,g_ms+=2000,none);
 bench("  фон",[&](int){aura.draw(canvas,g_ms,Gfx::Hole{119.5f,82.0f,66.0f});});
 bench("  промені",[&](int i){ScreenRenderer::drawEqualizer(canvas,s.spotify,0xFFFF,0xF800,g_ms+i*33);});
 bench("  тонарм",[&](int){ScreenRenderer::drawTonearm(canvas,ScreenRenderer::tonearmAngle(1.0f,0.4f),0xF800);});
 static const Gfx::Ring ring(119.5f,82.0f,72.0f,3.4f), bridge(Gfx::CX,Gfx::CY,116.5f,4.5f); bench("  кільце прогресу",[&](int){ring.fill(canvas,0,120);ring.progress(canvas,0.4f,0xF800);});
 bench("  світловий міст",[&](int){bridge.glow(canvas,0.5f,0.17f,0xF800,200);});
 bench("  назва",[&](int){ScreenRenderer::smoothMarquee(canvas,s.spotify.title,120,172,196,0xFFFF,LampFonts::title(),g_ms+1000,0,30.0f).draw(canvas);});
 bench("  назва зі шрифту",[&](int){ScreenRenderer::text(canvas,LampFonts::title(),s.spotify.title,120,172,0xFFFF);});
 s.spotify_view=1; run(s,1500); bench("кадр: обкладинка",[&](int){g_ms+=33;ScreenRenderer::drawSmartHub(canvas,vinyl,s,a,g_ms,stage);}); s.spotify_view=0;
 bench("кадр: клімат",[&](int){g_ms+=33;clr();ScreenRenderer::drawClimate(canvas,s);}); }
// Коротке кіно для README: обкладинка розкривається, лягає на платівку, платівка крутиться
static void film(AppState&s){ base(s); s.screen_mode=2; vinyl.setPivot(68,68); int n=0; char name[24];
 struct{const char*id,*title,*artist;int c[9];}list[]={{"sunset","Обійми","Океан Ельзи",{224,146,99,122,31,88,184,108,102}},{"paper","Плакала","KAZKA",{208,66,45,30,65,122,170,64,82}}};
 for(auto&x:list){ const int*c=x.c; song(s,x.id); track(s,x.title,x.artist,c[0],c[1],c[2],c[3],c[4],c[5],c[6],c[7],c[8],true); strcpy(s.spotify.track_id,x.id); run(s,1500);
  stage.introduce(g_ms); run(s,2300); for(int i=0;i<62;i++){run(s,66);snprintf(name,sizeof(name),"film_%03d",n++);save(name);} } }
// Власний вивід рядками має повертати кадр так само, як LovyanGFX: у пікселі записано його координату, краї не рахуємо, а сама бібліотека хибить на 1-2 пікселі
static void turnTest(){ LGFX_Sprite want; want.setColorDepth(16); want.createSprite(240,240); want.setPivot(120,120); canvas.setPivot(120,120); uint16_t*from=(uint16_t*)canvas.getBuffer(); int worst=0;
 for(int axis=0;axis<2;axis++){ for(int i=0;i<57600;i++)from[i]=axis?i/240:i%240;
  for(int deg:{0,45,133,294}){ want.fillScreen(0); canvas.pushRotated(&want,(float)deg); const uint16_t*w=(const uint16_t*)want.getBuffer(); static uint16_t line[240]; const float a=deg*0.017453293f;
   for(int y=0;y<240;y++){int xa,xb;Gfx::screenChord(y,xa,xb);Gfx::turnRow(line,from,y,0,240,cosf(a),sinf(a),256);for(int x=xa+3;x<xb-3;x++)worst=std::max(worst,abs((int)line[x]-(int)w[y*240+x]));} } }
 printf("поворот: зсув щонайбільше %d пікселя\n",worst); if(worst>2)exit(4); }
// Економний кадр музики (двома буферами, низ не чіпаємо, тонарм готовий) має бути таким самим, як намальований повністю на смітті
static int worstDiff(uint16_t a,uint16_t b){a=__builtin_bswap16(a);b=__builtin_bswap16(b);return std::max({abs((a>>11)-(b>>11)),abs(((a>>5)&63)-((b>>5)&63))/2,abs((a&31)-(b&31))});}
static void keepTest(AppState&s){ base(s); s.screen_mode=2; s.hud_until_ms=0; vinyl.setPivot(68,68); static uint16_t page[2][57600],full[57600]; for(auto&p:page)for(auto&x:p)x=(uint16_t)rand(); canvas.setBuffer(page[0],240,240,16);
 float ang=0,copy; int n=0,frames=0,bad=0,arm=0; const char*long_title="Stefania (Kalush Orchestra) — Eurovision 2022 Winner";
 auto frame=[&](int ms){ g_ms+=ms; canvas.setBuffer(page[n],240,240,16); ScreenRenderer::drawSmartHub(canvas,vinyl,s,ang,g_ms,stage); ScreenRenderer::drawPageIndicator(canvas,s); ScreenRenderer::drawHudToast(canvas,s,g_ms);
  for(auto&x:full)x=(uint16_t)rand(); canvas.setBuffer(full,240,240,16); copy=ang; ScreenRenderer::drawSmartHub(canvas,vinyl,s,copy,g_ms,stage); ScreenRenderer::drawPageIndicator(canvas,s); ScreenRenderer::drawHudToast(canvas,s,g_ms); ScreenRenderer::Footer::forget(full);
  for(int y=0;y<240;y++){int a,b;Gfx::seenChord(y,a,b);for(int x=a;x<b;x++){const int d=worstDiff(page[n][y*240+x],full[y*240+x]); if(x>=118&&x<226&&y>=14&&y<142){arm=std::max(arm,d);if(d>12)bad++;} else if(d){ if(!bad)printf("кадр %d: піксель %d,%d відрізняється на %d\n",frames,x,y,d); bad++; } } } n^=1; frames++; };
 auto run=[&](int k,int ms){for(int i=0;i<k;i++)frame(ms);};
 song(s,"sunset"); track(s,"Обійми","Океан Ельзи",224,146,99,122,31,88,184,108,102,true); strcpy(s.spotify.track_id,"sunset"); s.last_screen_switch_ms=g_ms; run(200,16);
 track(s,long_title,"Kalush Orchestra, Олег Псюк",30,137,124,197,52,70,42,112,82,true); run(700,16); s.spotify.playing=false; run(40,160); s.spotify.playing=true; run(60,22);
 stage.introduce(g_ms); run(420,16); s.showHudToast("Поворот екрана","180°"); run(150,16); s.setTelegramData("Максим","Привіт!"); s.tg_unread=true; run(6,60); s.tg_unread=false; run(80,16);
 song(s,"paper"); track(s,"Плакала","KAZKA",208,66,45,30,65,122,170,64,82,true); strcpy(s.spotify.track_id,"paper"); s.spotify.progress_ms=s.spotify.last_server_progress_ms=100000; run(1500,16); s.spotify_view=1; run(80,16); s.spotify_view=0; run(120,16);
 printf("економний кадр: %d кадрів, зайвих пікселів %d, тонарм відрізняється щонайбільше на %d з 31\n",frames,bad,arm); if(bad)exit(5); }
// На паузі все плавно завмирає: далі лампа не передає кадрів, тож вони мають бути однакові до пікселя, хоч би скільки минуло
static void restTest(AppState&s){ base(s); s.screen_mode=2; s.hud_until_ms=0; vinyl.setPivot(68,68); static uint16_t page[2][57600],was[57600]; int n=0,longest=0; float ang=0;
 auto fail=[](const char*why,int view,int lng){printf("пауза (вигляд %d, довга назва %d): %s\n",view,lng,why);exit(6);};
 auto frame=[&](int ms){ g_ms+=ms; canvas.setBuffer(page[n],240,240,16); ScreenRenderer::drawSmartHub(canvas,vinyl,s,ang,g_ms,stage); n^=1; return page[n^1]; };
 auto settle=[&](int view,int lng){ int ms=0; while(frame(16),!s.deck_still) if((ms+=16)>20000)fail("так і не завмерла",view,lng); longest=std::max(longest,ms); };
 auto stays=[&](int view,int lng){ frame(16); for(int k=0;k<40;k++){ memcpy(was,page[n^1],sizeof(was)); const uint16_t*b=frame(k%3?1000:150); if(!s.deck_still)fail("ожила сама",view,lng);
   for(int y=0;y<240;y++){int a,e;Gfx::seenChord(y,a,e);if(memcmp(was+y*240+a,b+y*240+a,(e-a)*2))fail("кадри різні",view,lng);} } };
 for(int view=0;view<2;view++)for(int lng=0;lng<2;lng++)for(int at=0;at<9;at++){ song(s,"sunset"); track(s,lng?"Stefania (Kalush Orchestra) — Eurovision 2022 Winner":"Обійми",lng?"Kalush Orchestra, Олег Псюк, Океан Ельзи":"Океан Ельзи",224,146,99,122,31,88,184,108,102,true); strcpy(s.spotify.track_id,"sunset"); s.spotify_view=view;
  for(int i=0;i<150+at*60;i++){frame(16);if(s.deck_still)fail("завмерла під час гри",view,lng);}
  s.spotify.playing=false; settle(view,lng); stays(view,lng);
  s.spotify_view=view^1; frame(400); if(s.deck_still)fail("обкладинка не поїхала",view,lng); frame(16); if(!stage.moving())fail("обкладинка стрибнула",view,lng); settle(view,lng); stays(view,lng);
  s.spotify.ambi_g^=64; frame(16); if(s.deck_still)fail("нові кольори не проступають",view,lng); settle(view,lng); stays(view,lng); }
 printf("пауза: завмирає щонайдовше за %.1f с, далі кадри однакові\n",longest/1000.0); }
int main(int c,char**v){ outdir=c>1?v[1]:"out"; canvas.setColorDepth(16);canvas.createSprite(240,240);vinyl.setColorDepth(16);vinyl.createSprite(136,136);qr.setColorDepth(16);
 AppState*sp=new AppState(); if(c>2&&!strcmp(v[2],"bench")) benchmarks(*sp); else if(c>2&&!strcmp(v[2],"film")) film(*sp); else scenes(*sp); turnTest(); keepTest(*new AppState()); restTest(*new AppState()); printf("ok\n"); }
