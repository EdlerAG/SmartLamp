#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdlib.h>
#include <stdio.h>
#include <math.h>
#include <ctype.h>
#ifdef __cplusplus
#include <algorithm>
#include <string>
#include <atomic>
#endif
#define memcpy_P memcpy
#define memcmp_P memcmp
#define pgm_read_ptr(p) (*(void* const*)(p))
#define strlen_P strlen
#define PROGMEM
#define IRAM_ATTR
#define DRAM_ATTR
#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define INPUT_PULLDOWN 3
#define PI 3.1415926535897932
#define TWO_PI 6.283185307179586
#define DEG_TO_RAD 0.017453292519943295
#define constrain(a,l,h) ((a)<(l)?(l):((a)>(h)?(h):(a)))
#define pgm_read_byte(p) (*(const uint8_t*)(p))
#define pgm_read_word(p) (*(const uint16_t*)(p))
#define pgm_read_dword(p) (*(const uint32_t*)(p))
#define radians(d) ((d)*DEG_TO_RAD)
#ifdef __cplusplus
using std::min; using std::max;
typedef bool boolean; typedef uint8_t byte;
extern uint32_t g_ms;
// На лампі unsigned long має 32 біти, а в Linux 64
static inline uint32_t millis(){return g_ms;}
static inline uint32_t micros(){return g_ms*1000UL;}
static inline void delay(unsigned long){}
static inline void delayMicroseconds(unsigned int){}
static inline void yield(){}
static inline void pinMode(int,int){}
static inline void digitalWrite(int,int){}
static inline int digitalRead(int){return 0;}
static inline long random(long m){return m? rand()%m:0;}
static inline long random(long a,long b){return a+(b>a? rand()%(b-a):0);}
static inline uint32_t esp_random(){return (uint32_t)rand();}
static inline void* ps_malloc(size_t n){return malloc(n);}
#ifndef __MINGW32__
#endif
static inline size_t strlcpy_(char*d,const char*s,size_t n){size_t l=strlen(s);if(n){size_t c=l<n-1?l:n-1;memcpy(d,s,c);d[c]=0;}return l;}
#define strlcpy strlcpy_
class String{ std::string s; public: String(const char*c=""):s(c?c:""){} String(int v):s(std::to_string(v)){}
 size_t length()const{return s.size();} const char* c_str()const{return s.c_str();} void reserve(size_t n){s.reserve(n);}
 String& operator+=(char c){s+=c;return *this;} String& operator+=(const char*c){s+=c;return *this;} String& operator+=(const String&o){s+=o.s;return *this;}
 bool startsWith(const String&o)const{return s.compare(0,o.s.size(),o.s)==0;} void toLowerCase(){for(char&c:s)c=(char)tolower((unsigned char)c);}
 bool operator==(const char*c)const{return s==c;} char operator[](size_t i)const{return s[i];}
 friend String operator+(String a,const String&b){a+=b;return a;} };
class Print{public: virtual ~Print(){} virtual size_t write(uint8_t)=0; virtual size_t write(const uint8_t*b,size_t n){size_t i=0;for(;i<n;i++)write(b[i]);return i;}
 size_t write(const char*c){return write((const uint8_t*)c,strlen(c));} size_t write(const char*c,size_t n){return write((const uint8_t*)c,n);} size_t print(const char*c){return write((const uint8_t*)c,strlen(c));} };
class Stream:public Print{public: size_t readBytes(uint8_t*,size_t){return 0;} int available(){return 0;} int read(){return -1;}};
static inline bool psramFound(){return true;}
static inline uint32_t getCpuFrequencyMhz(){return 240;}
struct HWSerial{ template<class...A> void printf(const char*,A...){} template<class T> void println(T){} void println(){} template<class T> void print(T){} }; static HWSerial Serial;
struct EspClass{ uint32_t getFreePsram(){return 6000000;} uint32_t getFreeHeap(){return 200000;} uint32_t getMaxAllocHeap(){return 200000;} void restart(){} }; static EspClass ESP;

#endif
#ifndef LAMP_FIXED_CLOCK
#define LAMP_FIXED_CLOCK
#ifdef __cplusplus
#include <time.h>
inline struct tm* localtime_r(const time_t*, struct tm* o) { *o = {}; o->tm_year=126; o->tm_mon=11; o->tm_mday=25; o->tm_wday=5; o->tm_hour=21; o->tm_min=47; o->tm_sec=23; return o; }
#endif
#endif
