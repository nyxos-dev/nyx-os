#!/usr/bin/env python3
"""Actual ARP cache and receive path with mocked Ethernet; no live NIC."""
from pathlib import Path
import argparse,re,subprocess,tempfile
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source-dir',type=Path);a=p.parse_args()
root=Path(__file__).resolve().parents[1];folder=a.source_dir or root/'kernel/net'
arp=re.sub(r'^#include[^\n]*\n','',(folder/'arp.c').read_text(encoding='utf-8'),flags=re.M)
prefix=r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
/* macOS headers define these as macros */
#undef htons
#undef ntohs
static uint16_t htons(uint16_t x){return (x<<8)|(x>>8);}
#define ntohs htons
#define memset_asm memset
typedef struct { char name[16]; uint8_t mac[6]; uint32_t ip; } net_iface_t;
static net_iface_t net_interfaces[8];
static int sent;
int eth_send(const uint8_t* m,uint16_t t,const uint8_t* d,uint32_t n,int i){
    (void)m;(void)t;(void)d;(void)i;sent++;return n;
}
static unsigned checks,failures;
#define CHECK(x) do {checks++;if(!(x)){failures++;printf("FAIL line %d: %s\n",__LINE__,#x);}}while(0)
"""
tests=r"""
static uint32_t addr(int last){return 10u|(2u<<16)|((uint32_t)last<<24);}
static void rx(int op,uint32_t from,uint32_t to,int tag){
    arp_packet_t q;memset(&q,0,sizeof(q));q.htype=htons(1);q.ptype=htons(0x800);
    q.hlen=6;q.plen=4;q.oper=htons(op);memset(q.sender_mac,tag,6);
    memcpy(q.sender_ip,&from,4);memcpy(q.target_ip,&to,4);
    arp_handle_packet((uint8_t*)&q,sizeof(q));
}
static int has(uint32_t ip,int tag){uint8_t m[6];return arp_cache_lookup(ip,m)&&m[0]==tag;}
static int used(void){int n=0;for(int i=0;i<arp_cache_size();i++)n+=arp_cache_entry(i,0,0);return n;}
int main(void){
    strcpy(net_interfaces[0].name,"lo");net_interfaces[0].ip=0x0100007F;
    strcpy(net_interfaces[1].name,"eth0");net_interfaces[1].ip=addr(15);
    CHECK(arp_parse_selftest()==0);arp_init();
    rx(2,addr(2),addr(15),2);CHECK(has(addr(2),2));
    /* unrelated chatter neither fills the cache nor evicts the gateway */
    for(int i=0;i<40;i++)rx(1,addr(50+i),addr(200),3);
    CHECK(has(addr(2),2)&&used()==1&&!sent);
    /* a known sender is refreshed by any packet; probes are never cached */
    rx(1,addr(2),addr(200),7);CHECK(has(addr(2),7));
    rx(1,0,addr(15),4);CHECK(!has(0,4)&&used()==1&&sent==1);
    /* requests to us are cached and answered; full cache evicts oldest first */
    for(int i=0;i<15;i++)rx(1,addr(50+i),addr(15),5);
    CHECK(used()==16&&sent==16&&has(addr(2),7));
    rx(2,addr(100),addr(15),6);CHECK(!has(addr(2),7)&&has(addr(50),5));
    rx(2,addr(101),addr(15),6);
    CHECK(!has(addr(50),5)&&has(addr(51),5)&&has(addr(100),6)&&has(addr(101),6));
    /* an unconfigured interface owns no address */
    arp_init();net_interfaces[1].ip=0;sent=0;rx(1,addr(9),0,8);CHECK(!used()&&!sent);
    printf("%u checks, %u failures\n",checks,failures);return failures!=0;
}
"""
with tempfile.TemporaryDirectory(prefix='nyx-arp-') as d:
    f=Path(d);(f/'test.c').write_text(prefix+arp+tests,encoding='utf-8')
    subprocess.run(['gcc','-std=gnu99','-Wall','-Wextra','-Werror','-O1','-fsanitize=address,undefined','-fno-sanitize-recover=all',str(f/'test.c'),'-o',str(f/'test')],check=True)
    subprocess.run([str(f/'test')],check=True)
