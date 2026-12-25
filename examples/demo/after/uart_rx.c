/* before/uart_rx.c의 결함을 고친 코드. 인터럽트는 head만, 읽는 쪽은 tail만 바꾼다. */
#include "uart_rx.h"

#define RX_SIZE 64U

static volatile uint8_t  rx_buf[RX_SIZE];
static volatile uint32_t rx_head;
static volatile uint32_t rx_tail;

void USART1_IRQHandler(void)
{
    /* c-check: allow cast-pointer-integer 수신 레지스터 주소, 데이터시트의 메모리 맵 */
    uint8_t  data = *(volatile uint8_t *)0x40011004U;
    uint32_t head = rx_head;
    uint32_t next = (head + 1U) % RX_SIZE;

    if (next != rx_tail)
    {
        rx_buf[head] = data;
        rx_head = next;
    }
}

bool uart_read(uint8_t *out)
{
    bool     ok = false;
    uint32_t tail = rx_tail;

    if (tail != rx_head)
    {
        *out = rx_buf[tail];
        rx_tail = (tail + 1U) % RX_SIZE;
        ok = true;
    }
    return ok;
}
