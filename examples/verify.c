/* 설치 확인용. 일부러 결함을 넣었다. */
#include <stdint.h>
#include <stdlib.h>

int32_t verify_types(uint32_t a, int32_t b);
void verify_free(void);

int32_t verify_types(uint32_t a, int32_t b)
{
    int32_t r = 010;
    if (a > b)
    {
        goto end;
    }
    r = 1;
end:
    return r;
}

void verify_free(void)
{
    int32_t *p = malloc(sizeof(int32_t));
    if (p != NULL)
    {
        *p = 1;
        free(p);
        free(p);
    }
}
