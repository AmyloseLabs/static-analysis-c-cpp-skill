/* 점검 예제. 일부러 결함을 넣었다. */
#include "uart_rx.h"

#define RX_SIZE 64U

static uint8_t  rx_buf[RX_SIZE];
static uint32_t rx_count;

void USART1_IRQHandler(void)
{
    rx_buf[rx_count % RX_SIZE] = *(volatile uint8_t *)0x40011004U;
    rx_count++;
}

bool uart_read(int16_t index, uint8_t *out)
{
    bool ok;

    if (index < rx_count)
    {
        *out = rx_buf[index];
        rx_count--;
        ok = true;
    }
    return ok;
}
