#ifndef UART_RX_H
#define UART_RX_H

#include <stdbool.h>
#include <stdint.h>

void USART1_IRQHandler(void);
bool uart_read(uint8_t *out);

#endif
