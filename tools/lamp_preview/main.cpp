#include <Arduino.h>
#include <SPI.h>
uint32_t g_ms = 100000; SPIClass SPI;
#include <LovyanGFX.hpp>
// Годинник лампи йде разом із вигаданим часом: 26 грудня 2026
static time_t lampTime(time_t*){ return (time_t)(1798314400+g_ms/1000); }
#define time(p) lampTime(p)
#include "ui/ScreenRenderer.h"
#include "ui/SongArt.h"
#include "ui/SongSwitch.h"
#include <chrono>
#include <array>
#include <functional>
#include <vector>
static LGFX_Sprite canvas, vinyl, qr; static char qrs[180]="";
static std::string outdir; static SongArt art; static ScreenRenderer::CoverStage stage;
static void save(const char*n){ std::string p=outdir+"/"+n+".ppm"; FILE*f=fopen(p.c_str(),"wb"); fprintf(f,"P6 240 240 255\n");
 const uint16_t*b=(const uint16_t*)canvas.getBuffer(); for(int i=0;i<57600;i++){uint16_t v=__builtin_bswap16(b[i]);uint8_t c[3]={(uint8_t)((v>>11)*255/31),(uint8_t)(((v>>5)&63)*255/63),(uint8_t)((v&31)*255/31)};fwrite(c,1,3,f);} fclose(f);}
static void clr(){ScreenRenderer::Footer::forget(canvas.getBuffer());canvas.clearClipRect();canvas.setTextDatum(textdatum_t::middle_center);canvas.fillScreen(HallmarkTheme::BG_PRIMARY);}
static void hud(AppState&s){if(s.isHudActive(g_ms))Gfx::dim(canvas,12);ScreenRenderer::drawHudToast(canvas,s,g_ms);}
#include "scenes.h"
// Порівняння швидкості малювання: на комп'ютері важливі не мілісекунди, а хто за кого швидший
template <typename F> static void bench(const char*name,F f){ using C=std::chrono::steady_clock; double best=1e9; for(int k=0;k<7;k++){auto a=C::now();for(int i=0;i<200;i++)f(i);best=std::min(best,std::chrono::duration<double,std::micro>(C::now()-a).count()/200);} printf("%-34s %8.1f us\n",name,best);}
// Скільки коштує кадр кожного вікна, крім музики
static void windows(AppState&s){ using namespace ScreenRenderer; base(s); s.hud_until_ms=0; qr.createSprite(110,110); const Gfx::Ring ring(Gfx::CX,Gfx::CY,116.0f,4.0f);
 bench("  тло (aura)",[&](int){Gfx::aura(canvas,{46,36,29},{6,5,4});}); bench("  риски годинника (bezel)",[&](int i){drawBezel(canvas,i%60);}); bench("  кільце на весь екран",[&](int){ring.fill(canvas,0xFFFF,180);});
 bench("  час великими цифрами",[&](int){text(canvas,LampFonts::clock(),"22:48",120,90,0xFFFF);}); bench("  рядок тексту",[&](int){text(canvas,LampFonts::body(),"Утримуй ліву: вихід",120,190,0xFFFF);});
 s.climate_bg_style=1; bench("вікно: жива аура",[&](int){g_ms+=100;drawClimate(canvas,s,g_ms);}); s.climate_bg_style=0;
 bench("вікно: годинник зі стрілками",[&](int){g_ms+=40;drawAnalogClock(canvas,s,g_ms);});
 bench("вікно: гіфка з годинником",[&](int){g_ms+=80;drawLivingGif(canvas,s,g_ms,true);});
 s.timerStart(25); bench("вікно: таймер",[&](int){g_ms+=100;drawTimer(canvas,s,g_ms);}); s.timerStop();
 s.setTelegramData("Максим","Доброго ранку! Кава вже на столі, не забудь парасольку, після обіду обіцяють дощ. Увечері заїду по тебе о сьомій, а потім підемо гуляти на набережну"); bench("вікно: повідомлення",[&](int){g_ms+=66;drawTelegram(canvas,s,g_ms);});
 bench("вікно: свято",[&](int){g_ms+=40;drawBirthdayCelebrate(canvas,s,g_ms);});
 s.setNetworkInfo("Home_WiFi_5G","192.168.1.47"); bench("вікно: мережа з QR",[&](int){drawNetworkDiag(canvas,qr,qrs,sizeof(qrs),s);});
 for(auto st:{OnboardingStep::WIZ_STEP_WELCOME_SOUND,OnboardingStep::WIZ_STEP_WIFI_AP,OnboardingStep::WIZ_STEP_CONNECTING,OnboardingStep::WIZ_STEP_DONE}){ s.onboarding_step=st; char n[48]; snprintf(n,sizeof(n),"вікно: перший запуск, крок %d",(int)st); bench(n,[&](int){g_ms+=33;drawOnboardingWizard(canvas,qr,qrs,sizeof(qrs),s);}); }
 s.portal_code_until_ms=g_ms+90000; bench("вікно: код сторінки",[&](int){drawPortalCode(canvas,s,g_ms);}); bench("вікно: оновлення",[&](int){drawOta(canvas,s);}); s.showHudToast("Поворот екрана","180°"); bench("  підказка поверх вікна",[&](int){::hud(s);}); s.hud_until_ms=0; }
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
 bench("кадр: клімат",[&](int){g_ms+=33;clr();ScreenRenderer::drawClimate(canvas,s,g_ms);}); windows(s); }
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
 auto frame=[&](int ms){ g_ms+=ms; canvas.setBuffer(page[n],240,240,16); ScreenRenderer::drawSmartHub(canvas,vinyl,s,ang,g_ms,stage); ScreenRenderer::drawPageIndicator(canvas,s); hud(s);
  for(auto&x:full)x=(uint16_t)rand(); canvas.setBuffer(full,240,240,16); copy=ang; ScreenRenderer::drawSmartHub(canvas,vinyl,s,copy,g_ms,stage); ScreenRenderer::drawPageIndicator(canvas,s); hud(s); ScreenRenderer::Footer::forget(full);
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
// Лампа малює рідше, але на склі завжди те, що має бути: порівнюємо показане з намальованим повністю щойно
static void paceTest(AppState&s){ using namespace ScreenRenderer; base(s); s.onboarded=true; s.media_expire_ms=0; static uint16_t shown[57600],full[57600],store[57600]; float ang=0;
 auto window=[&](){ canvas.fillScreen(0); switch(s.screen_mode){case SCREEN_CLIMATE:drawClimate(canvas,s,g_ms);break;case SCREEN_TIMER:drawTimer(canvas,s,g_ms);break;case SCREEN_LIVING_GIF:drawAnalogClock(canvas,s,g_ms);break;default:drawSmartHub(canvas,vinyl,s,ang,g_ms,stage);} drawPageIndicator(canvas,s); };
 // still: картинка має збігатися весь час, а не лише в мить малювання; до якого радіуса порівнюємо
 auto live=[&](const char*name,int seconds,bool still,int radius,int most,std::function<void(int)> event){ ScreenPace pace; bool kept=false; uint8_t was=0; int frames=0,late=0,worst=0; s.ui_force_dirty=true; const uint32_t from=g_ms;
  auto same=[&](){ for(int y=0;y<240;y++){int a,e;Gfx::seenChord(y,a,e);const float d=y-119.5f;if(fabsf(d)>=radius)continue;const int h=(int)sqrtf(radius*radius-d*d);a=std::max(a,120-h);e=std::min(e,120+h);if(a<e&&memcmp(shown+y*240+a,full+y*240+a,(e-a)*2))return false;}return true; };
  auto truth=[&](){ canvas.setBuffer(full,240,240,16); window(); hud(s); canvas.setBuffer(shown,240,240,16); };
  canvas.setBuffer(shown,240,240,16);
  while(g_ms-from<(uint32_t)seconds*1000){ g_ms+=5; event((int)(g_ms-from)); s.updateTimer(g_ms); const uint8_t busy=(s.isHudActive(g_ms)?1:0)|(AppState::ago(g_ms,s.last_screen_switch_ms)<=2500?4:0); if(was&~busy)s.ui_force_dirty=true; was=busy;
   if(pace.due(s,g_ms,ScreenPace::normal(s,g_ms,false),ScreenPace::tick(s))){ kept=withHud(canvas,s,g_ms,store,kept&&!pace.wasForced()&&!pace.wasTicked(),window); frames++; truth(); if(!same()){printf("%s: кадр на %u мс не такий, як треба\n",name,g_ms-from);exit(7);} }
   else if(still&&g_ms%20==0){ truth(); late=same()?0:late+20; worst=std::max(worst,late); if(late>60&&!(s.isHudActive(g_ms)&&s.hud_until_ms-g_ms<=ScreenPace::HUD_OUT_MS)){printf("%s: на %u мс екран відстав\n",name,g_ms-from);exit(7);} } }
  const int rate=frames*60/seconds; printf("%-38s %5d кадрів за хвилину%s\n",name,rate,still?", на склі завжди правильно":""); if(rate>most){printf("забагато\n");exit(7);} };
 auto nothing=[](int){}; auto quiet=[&](){ s.hud_until_ms=0; s.last_user_activity_ms=g_ms-ScreenPace::PULSE_MS-1000; s.last_screen_switch_ms=g_ms-9000; };
 quiet(); s.screen_mode=SCREEN_CLIMATE; live("годинник",60,true,120,62,nothing);
 live("годинник і подія",40,true,120,64,[&](int t){if(t==7005)s.setCalendarEvent("Зустріч","18:30",false);if(t==30005)s.clearCalendarEvent();});
 live("годинник і підказки",20,true,120,260,[&](int t){if(t==3105)s.showHudToast("Яскравість","40%");if(t==3705)s.showHudToast("Яскравість","60%");if(t==9995)s.showHudToast("Звук","Тихо");}); quiet();
 s.screen_mode=SCREEN_TIMER; live("таймер до запуску",30,true,120,34,nothing); s.timerStart(25); quiet(); live("таймер на 25 хв",60,true,98,64,nothing);
 s.timerStart(150); quiet(); live("таймер на 150 хв",60,true,98,64,nothing); s.timerStart(1); quiet(); live("таймер на 1 хв",40,true,98,760,nothing);
 s.timerStart(25); s.timerStartPause(); live("таймер на паузі, перша хвилина",55,false,120,920,nothing); g_ms+=6000; live("таймер на паузі далі",60,true,120,34,nothing); s.timerStop(); quiet();
 s.screen_mode=SCREEN_SMART_HUB; s.setTelegramData("Максим","Доброго ранку! Кава вже на столі, не забудь парасольку, після обіду обіцяють дощ. Увечері заїду по тебе о сьомій, а потім підемо гуляти на набережну"); s.tg_unread=true; s.registerActivity();
 live("повідомлення, перша хвилина",55,false,120,1210,nothing); g_ms+=6000; live("повідомлення далі",60,false,120,124,nothing); s.tg_unread=false; s.screen_mode=SCREEN_LIVING_GIF; live("годинник зі стрілками",20,false,120,1210,nothing); }
// Годинник: текст береться з попереднього кадру, міняються лише світіння й секунди. Краї літер за п'ять секунд не мають помітно відстати
static void glowTest(AppState&s){ using namespace ScreenRenderer; base(s); static uint16_t page[2][57600],full[57600]; static uint8_t map[57600]; int worst=0,wrong=0,n=0,at=0;
 for(int style=0;style<2;style++)for(auto rgb:std::vector<std::array<int,3>>{{0,0,0},{255,60,40},{60,120,255},{255,255,255}}){ s.climate_bg_style=style; s.ambi_r=rgb[0];s.ambi_g=rgb[1];s.ambi_b=rgb[2]; uint32_t text=0;
  for(int i=0;i<200;i++){ g_ms+=100; canvas.setBuffer(page[n],240,240,16); const ClimateGlow now=climateGlow(s,g_ms);
   if(i==0||climateTextKey(g_ms)!=text){drawClimate(canvas,s,g_ms,map);text=climateTextKey(g_ms);} else {Gfx::auraMix(now.center,now.edge);for(int y=0;y<240;y+=10)Gfx::auraUnder(page[n],page[n^1],map,y,y+10);drawBezel(canvas,currentSecond(s),now.accent);}
   canvas.setBuffer(full,240,240,16); drawClimate(canvas,s,g_ms);
   for(int y=0;y<240;y++){int a,b;Gfx::seenChord(y,a,b);for(int x=a;x<b;x++){const int k=y*240+x,d=worstDiff(page[n][k],full[k]);if(!d)continue;int&most=map[k]!=255?wrong:worst;if(d>most&&map[k]!=255)at=k;most=std::max(most,d);}} n^=1; } }
 printf("годинник зі світінням: тло відрізняється щонайбільше на %d (%d,%d), краї літер на %d з 31\n",wrong,at%240,at/240,worst); if(wrong>1||worst>5)exit(8);
 bench("вікно: годинник, лише світіння",[&](int){g_ms+=100;const ClimateGlow c=climateGlow(s,g_ms);canvas.setBuffer(page[n],240,240,16);Gfx::auraMix(c.center,c.edge);Gfx::auraUnder(page[n],page[n^1],map,0,240);drawBezel(canvas,currentSecond(s),c.accent);}); s.climate_bg_style=0; }
// Повільне світіння має текти і вдень, і на притлумленому екрані: світло всього екрана між сусідніми кадрами не стрибає
static void flickerTest(){ static uint16_t row[240]; auto level=[](uint16_t v){v=__builtin_bswap16(v);return 0.21*pow((v>>11)/31.0,2.2)+0.72*pow(((v>>5)&63)/63.0,2.2)+0.07*pow((v&31)/31.0,2.2);}; double most=0;
 for(auto rgb:std::vector<std::array<int,3>>{{54,48,44},{200,90,60},{60,120,255}})for(int light:{256,70})for(float turn:{0.0f,5.131f}){ double was=-1,lo=1e9,hi=0,jump=0,sum=0; int k=0;
  for(int ms=0;ms<4200;ms+=100,k++){ const float f=0.40f+0.07f*sinf(ms*0.0015f); Gfx::aura(canvas,{rgb[0]*f,rgb[1]*f,rgb[2]*f},{rgb[0]*.07f,rgb[1]*.07f,rgb[2]*.07f}); double t=0;
   for(int y=0;y<240;y++){Gfx::turnRow(row,(const uint16_t*)canvas.getBuffer(),y,0,240,cosf(turn),sinf(turn),light);for(int x=0;x<240;x++)t+=level(row[x]);} if(was>=0)jump=std::max(jump,fabs(t-was)); was=t; sum+=t; lo=std::min(lo,t); hi=std::max(hi,t); }
  const double part=100*jump/(sum/k); most=std::max(most,part); printf("світіння %3d,%3d,%3d яскравість %3d%% поворот %3.0f: найбільший стрибок %.1f%%\n",rgb[0],rgb[1],rgb[2],light*100/256,turn*57.3,part); }
 if(most>12)exit(9); }
int main(int c,char**v){ outdir=c>1?v[1]:"out"; canvas.setColorDepth(16);canvas.createSprite(240,240);vinyl.setColorDepth(16);vinyl.createSprite(136,136);qr.setColorDepth(16);
 AppState*sp=new AppState(); if(c>2&&!strcmp(v[2],"bench")) benchmarks(*sp); else if(c>2&&!strcmp(v[2],"film")) film(*sp); else scenes(*sp); turnTest(); keepTest(*new AppState()); restTest(*new AppState()); paceTest(*new AppState()); glowTest(*new AppState()); flickerTest(); printf("ok\n"); }
