// Сцени попереднього перегляду: стан лампи -> кадр 240x240
static void base(AppState&s){ s.time_synced=true; strcpy(s.time_str,"21:47"); s.sensors_valid=true;s.sht_connected=true;s.bmp_connected=true;s.pressure_valid=true;
 s.temperature=22.4f;s.humidity=47;s.pressure=751;s.pressure_diff=0.6f;s.outdoor_temp=-3;strcpy(s.outdoor_desc,"Невеликий сніг");s.wifi_connected=true;s.oracle_online=true;s.sys_ui_state=SystemUiState::SYS_NORMAL;}
static void track(AppState&s,const char*t,const char*a,int r,int g,int b,int r2,int g2,int b2,int r3,int g3,int b3,bool play){
 strncpy(s.spotify.title,t,sizeof(s.spotify.title)-1);strncpy(s.spotify.artist,a,sizeof(s.spotify.artist)-1);strcpy(s.spotify.track_id,"x");
 s.spotify.ambi_r=r;s.spotify.ambi_g=g;s.spotify.ambi_b=b;s.spotify.ambi2_r=r2;s.spotify.ambi2_g=g2;s.spotify.ambi2_b=b2;s.spotify.ambi3_r=r3;s.spotify.ambi3_g=g3;s.spotify.ambi3_b=b3;
 s.spotify.playing=play;s.spotify.duration_ms=227000;s.spotify.progress_ms=94000;s.spotify.last_server_progress_ms=94000;s.spotify.last_sync_millis=g_ms;s.spotify.bpm=118;s.spotify.energy=70;}
// Обкладинка з covers.py пакетом, який лампі надсилає сервер: платівка й обкладинка на весь екран
static void package(const char*name,uint8_t*d){ std::string p=outdir+"/"+name+".cover"; memset(d,0,SongArt::HEAD); memcpy(d,"ART1",4); strncpy((char*)d+4,name,35);
 uint8_t*c=d+SongArt::HEAD+SongArt::DISC; FILE*f=fopen(p.c_str(),"rb"); if(!f||fread(c,1,SongArt::COVER,f)!=SongArt::COVER){printf("no cover %s\n",name);exit(1);} fclose(f);
 static LGFX_Sprite disc; if(!disc.getBuffer()){disc.setColorDepth(16);disc.createSprite(136,136);} ScreenRenderer::drawDefaultVinyl(disc); uint16_t*v=(uint16_t*)disc.getBuffer(); const uint16_t*full=(const uint16_t*)c;
 for(int y=0;y<136;y++)for(int x=0;x<136;x++){float dx=x-67.5f,dy=y-67.5f,r=sqrtf(dx*dx+dy*dy);if(r<54&&r>6)v[y*136+x]=full[(int)(120+dy*2.2f)*240+(int)(120+dx*2.2f)];}
 memcpy(d+SongArt::HEAD,v,SongArt::DISC); }
static void load(const char*name){ art.begin(name,false); package(name,art.buffer()); if(!art.received())exit(2); art.finish(); }
static void song(AppState&s,const char*name){ load(name); art.take(name); strcpy(s.spotify.track_id,name); ScreenRenderer::putDisc(vinyl,art.disc());
 stage=ScreenRenderer::CoverStage(); stage.full=art.full(); stage.half=art.half(); stage.version=art.version(); }
static void run(AppState&s,int ms){ static float ang=0; for(int t=0;t<ms;t+=33){g_ms+=33;clr();ScreenRenderer::drawSmartHub(canvas,vinyl,s,ang,g_ms,stage);ScreenRenderer::drawPageIndicator(canvas,s);} }
static void hub(AppState&s,const char*n){run(s,2970);save(n);}
static void covers(AppState&s){
 struct{const char*id,*title,*artist;int c[9];}list[]={{"sunset","Обійми","Океан Ельзи",{224,146,99,122,31,88,184,108,102}},{"paper","Плакала","KAZKA",{208,66,45,30,65,122,170,64,82}},
  {"night","Відпусти","Один в каное",{54,64,137,69,57,123,58,81,112}},{"poster","Stefania (Kalush Orchestra) — Eurovision 2022 Winner","Kalush Orchestra, Олег Псюк",{30,137,124,197,52,70,42,112,82}}};
 for(auto&x:list){ const int*c=x.c; song(s,x.id); track(s,x.title,x.artist,c[0],c[1],c[2],c[3],c[4],c[5],c[6],c[7],c[8],true); strcpy(s.spotify.track_id,x.id); run(s,1500);
  stage.introduce(g_ms); run(s,2000); save((std::string(x.id)+"_1open").c_str());
  if(&x==list){ run(s,2300); for(int i=0;i<6;i++){run(s,132);save(("move_"+std::to_string(i)).c_str());} run(s,900);} else run(s,5000);
  save((std::string(x.id)+"_2vinyl").c_str()); s.spotify_view=1; run(s,1500); save((std::string(x.id)+"_3cover").c_str());
  s.spotify.playing=false; run(s,600); save((std::string(x.id)+"_4pause").c_str()); s.spotify_view=0; s.spotify.playing=true; run(s,1200); } }
// Зміна пісні такою, як її робить лампа: новина від сервера, пакет обкладинки, один перехід
static void change(AppState&s){ song(s,"sunset"); track(s,"Обійми","Океан Ельзи",224,146,99,122,31,88,184,108,102,true); strcpy(s.spotify.track_id,"sunset"); s.song_in_ms=0; s.song_next=SpotifyTrackInfo(); run(s,3000);
 SpotifyTrackInfo*in=SongSwitch::target(s,"paper",g_ms); strcpy(in->title,"Плакала");strcpy(in->artist,"KAZKA");in->duration_ms=227000;in->playing=true;
 for(int i=0;i<3;i++){SongSwitch::step(s,art,true,g_ms);run(s,33);} save("change_00wait"); load("paper"); {const uint8_t rgb[9]={208,66,45,30,65,122,170,64,82};memcpy(art.buffer()+40,rgb,9);} SongSwitch::Change c=SongSwitch::step(s,art,true,g_ms); if(!c.song||!c.art){printf("change failed\n");exit(3);}
 stage.full=art.full();stage.half=art.half();stage.version=art.version();stage.introduce(g_ms); bool waits=true; char n[24];
 for(int i=1;i<=24;i++){run(s,33);if(waits&&stage.discFree()){ScreenRenderer::putDisc(vinyl,art.disc());waits=false;} if(i%3==1){snprintf(n,sizeof(n),"change_%02d",i);save(n);}}
 run(s,3500); for(int i=0;i<5;i++){run(s,198);snprintf(n,sizeof(n),"change_%02dback",50+i);save(n);} }
static void scenes(AppState&s){ using namespace ScreenRenderer; base(s); qr.createSprite(110,110);
 clr();drawClimate(canvas,s);drawPageIndicator(canvas,s);save("climate");
 s.temperature=-0.5f;s.light_mode=1;s.outdoor_temp=999;clr();drawClimate(canvas,s);drawPageIndicator(canvas,s);save("climate_neg");
 s.sensors_valid=false;s.sht_connected=false;s.outdoor_temp=-0.3f;s.climate_bg_style=1;s.ambi_r=200;s.ambi_g=90;s.ambi_b=120;clr();drawClimate(canvas,s);save("climate_aura"); base(s);s.climate_bg_style=0;
 clr();drawTimer(canvas,s,g_ms);save("timer_setup");s.timerStart(25);g_ms+=457000;clr();drawTimer(canvas,s,g_ms);save("timer_run");s.timerStartPause();clr();drawTimer(canvas,s,g_ms);save("timer_pause");s.timerStart(150);clr();drawTimer(canvas,s,g_ms);save("timer_long");
 s.timerStart(25);g_ms+=1500000;s.updateTimer(g_ms);clr();drawTimer(canvas,s,g_ms);save("timer_done");s.timerStop();
 s.screen_mode=2; vinyl.setPivot(68,68);covers(s);change(s);song(s,"sunset");track(s,"Обійми","Океан Ельзи",196,84,60,60,70,120,230,180,90,true);hub(s,"spotify_play");
 track(s,"Stefania (Kalush Orchestra) — Eurovision 2022 Winner","Kalush Orchestra, Олег Псюк",70,130,220,160,60,180,240,200,80,false);hub(s,"spotify_pause");
 {strcpy(s.spotify.title,"");strcpy(s.spotify.artist,"");s.spotify.track_id[0]=0;s.spotify.playing=false;s.spotify.duration_ms=0;s.spotify.progress_ms=0;s.spotify.last_server_progress_ms=0;s.spotify.ambi_r=s.spotify.ambi_g=s.spotify.ambi_b=0;s.spotify.ambi2_r=s.spotify.ambi2_g=s.spotify.ambi2_b=0;s.spotify.ambi3_r=s.spotify.ambi3_g=s.spotify.ambi3_b=0;putDisc(vinyl,nullptr);stage=CoverStage();hub(s,"spotify_empty");}
 s.tg_unread=true;s.setTelegramData("Максим","Привіт! Як минув день? Я вже їду додому, купити щось смачне до чаю?");clr();{float a=0;drawSmartHub(canvas,vinyl,s,a,g_ms,stage);}save("telegram");
 s.setTelegramData("Максим","Доброго ранку ❤️❤️ «Кава» вже на столі — не забудь парасольку, після обіду обіцяють дощ. Увечері заїду по тебе о сьомій, а потім підемо гуляти на набережну 😊");clr();{float a=0;drawSmartHub(canvas,vinyl,s,a,g_ms-g_ms%12000,stage);}save("telegram_long");s.tg_unread=false;
 s.cal_active=false;s.setCalendarEvent("Зустріч з Оленою в кав'ярні","18:30",true);clr();s.screen_mode=0;drawClimate(canvas,s);save("climate_event");s.clearCalendarEvent();
 s.setQuietHours(true);s.light_mode=12;s.outdoor_temp=999;clr();drawClimate(canvas,s);save("climate_dnd");s.setQuietHours(false);s.outdoor_temp=7;strcpy(s.outdoor_desc,"Сонячно");s.light_mode=0;clr();drawClimate(canvas,s);save("climate_sun");base(s);
 s.screen_mode=1;clr();drawLivingGif(canvas,s,g_ms,false);drawPageIndicator(canvas,s);save("saver");
 s.screen_mode=0;clr();drawClimate(canvas,s);s.showHudToast("Поворот екрана","180°");drawHudToast(canvas,s,g_ms);save("hud1");
 s.hud_until_ms=0;clr();drawClimate(canvas,s);CommandRouter::setLightMode(s,2);drawHudToast(canvas,s,g_ms);save("hud2");s.hud_until_ms=0;
 strcpy(s.claim_secret,"aB3dE5gH7jK9");
 const OnboardingStep st[]={OnboardingStep::WIZ_STEP_WELCOME_SOUND,OnboardingStep::WIZ_STEP_WIFI_AP,OnboardingStep::WIZ_STEP_TG_BOT,OnboardingStep::WIZ_STEP_CONNECTING,OnboardingStep::WIZ_STEP_WAITING_CHECKLIST,OnboardingStep::WIZ_STEP_DONE};
 const char*nm[]={"wiz1_sound","wiz2_wifi","wiz3_bot","wiz4_conn","wiz5_check","wiz6_done"};
 s.wifi_connected=true;s.wifi_joined_ms=g_ms-3000;s.setNetworkInfo("MagicBox-4F2A","192.168.4.1");strcpy(s.ap_password,"k7mw3xhp");s.setup_bitmask=0x0B;for(int i=0;i<6;i++){s.wifi_connected=i!=3;s.onboarding_step=st[i];clr();drawOnboardingWizard(canvas,qr,qrs,sizeof(qrs),s);save(nm[i]);}
 s.setNetworkInfo("Home_WiFi_5G","192.168.1.47");s.wifi_rssi=-58;clr();drawNetworkDiag(canvas,qr,qrs,sizeof(qrs),s);save("diag");
 s.setNetworkInfo("MagicBox-4F2A","192.168.4.1");strcpy(s.ap_password,"k7mw3xhp");clr();drawHotspot(canvas,qr,qrs,sizeof(qrs),s);save("hotspot");s.ap_clients=1;clr();drawHotspot(canvas,qr,qrs,sizeof(qrs),s);save("hotspot_joined");
 s.wifi_join=WifiJoin::WRONG_PASSWORD;clr();drawHotspot(canvas,qr,qrs,sizeof(qrs),s);save("hotspot_wrong");s.ap_clients=0;s.wifi_join=WifiJoin::NOT_FOUND;clr();drawHotspot(canvas,qr,qrs,sizeof(qrs),s);save("hotspot_missing");s.wifi_join=WifiJoin::NONE;
 s.onboarding_step=OnboardingStep::WIZ_STEP_CONNECTING;s.wifi_connected=true;s.wifi_joined_ms=g_ms-30000;clr();drawOnboardingWizard(canvas,qr,qrs,sizeof(qrs),s);save("wiz4_silent");
 strcpy(s.portal_code,"482716");s.portal_code_until_ms=g_ms+84000;clr();drawPortalCode(canvas,s,g_ms);save("code");
 s.setNetworkInfo("MagicBox-4F2A","192.168.4.1");strcpy(s.ap_password,"k7mw3xhp");s.ap_clients=0;s.ap_mode_active=true;drawRescue(canvas,qr,qrs,sizeof(qrs),s);save("rescue");s.ap_mode_active=false;drawRescue(canvas,qr,qrs,sizeof(qrs),s);save("rescue_start");
 s.ota_progress=63;clr();drawOta(canvas,s);save("ota");
 clr();strcpy(s.birthday_name,"Оленку");drawBirthdayCelebrate(canvas,s,g_ms);save("birthday");
}
