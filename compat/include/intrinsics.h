/* IAR 내장 함수 선언을 대신한다. 분석에만 쓰며 빌드에는 쓰지 않는다. */
#ifndef C_CHECK_INTRINSICS_H
#define C_CHECK_INTRINSICS_H
void __disable_interrupt(void);
void __enable_interrupt(void);
void __no_operation(void);
void __WFI(void);
void __WFE(void);
void __SEV(void);
void __DSB(void);
void __ISB(void);
void __DMB(void);
unsigned long __get_PRIMASK(void);
void __set_PRIMASK(unsigned long value);
unsigned long __get_BASEPRI(void);
void __set_BASEPRI(unsigned long value);
unsigned long __get_interrupt_state(void);
void __set_interrupt_state(unsigned long state);
unsigned long __REV(unsigned long value);
unsigned char __CLZ(unsigned long value);
#endif
