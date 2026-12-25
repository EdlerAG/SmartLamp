#pragma once
typedef void* QueueHandle_t;
static inline QueueHandle_t xQueueCreate(int,int){return (void*)1;}
static inline int xQueueSend(QueueHandle_t,const void*,int){return 1;}
static inline int xQueueReceive(QueueHandle_t,void*,int){return 0;}
