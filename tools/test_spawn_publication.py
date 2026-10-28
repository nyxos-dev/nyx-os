#!/usr/bin/env python3
"""Run the actual spawn path with child retirement at scheduler publication."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from test_process_reap import function

ROOT = Path(__file__).resolve().parents[1]
PREFIX = r'''
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
typedef struct {uint32_t pid,ppid,sched_managed;char cmdline[256];} process_t;
static process_t *created, parent;
static process_t published;
static uint8_t data[1]={1};
static int open_result, empty_file, missing_data, valid, load_result, load_null;
static int closes, loads, named, enabled, destroyed, retire, no_parent, fail_redirect;
static int redirects, append[2];
static const char *paths[2];
static char *const *loaded_argv;
static int loaded_argc;
static unsigned checks, failures;
#define CHECK(x) do {checks++;if(!(x)){failures++;printf("FAIL %d: %s\n",__LINE__,#x);}} while(0)
static int vfs_open(const char *p,int f,int m){CHECK(p&&!f&&!m);return open_result;}
static uint32_t vfs_fsize(int f){CHECK(f==7);return empty_file?0:sizeof(data);}
static uint8_t *vfs_fdata(int f){CHECK(f==7);return missing_data?NULL:data;}
static void vfs_close(int f){CHECK(f==7&&closes==0);closes++;}
static int elf_validate(uint8_t *d,uint32_t n){CHECK(d==data&&n==sizeof(data)&&!closes);return valid;}
static int elf_load_args(uint8_t *d,uint32_t n,char *const *a,int c,process_t **p) {
    CHECK(d==data&&n==sizeof(data)&&!closes);loads++;loaded_argv=a;loaded_argc=c;
    if(load_result||load_null)return load_result;
    created=calloc(1,sizeof(*created));if(!created)abort();
    created->pid=21;*p=created;return 0;
}
static void proc_set_comm(process_t *p,const char *n){CHECK(p==created&&n&&closes==1&&!p->sched_managed);named++;}
process_t *get_current_process(void){return no_parent?NULL:&parent;}
static int install_child_fd_redirect(process_t *p,int slot,const char *name,int mode) {
    CHECK(p==created&&!p->sched_managed&&named==1&&slot==redirects+1);
    CHECK(p->ppid==(no_parent?0:parent.pid));
    CHECK(slot==1||slot==2);paths[slot-1]=name;append[slot-1]=mode;redirects++;
    return slot==fail_redirect?-1:0;
}
static void destroy_process(uint64_t pid) {
    CHECK(created&&created->pid==pid&&!created->sched_managed&&!enabled);
    destroyed++;free(created);created=NULL;
}
static void sched_enable(void) {
    CHECK(created&&created->sched_managed&&named==1&&closes==1&&redirects==2);
    published=*created;enabled++;
    if(retire){free(created);created=NULL;}
}
'''
TESTS = r'''
static void reset(void) {
    free(created);created=NULL;memset(&published,0,sizeof published);
    memset(paths,0,sizeof paths);memset(append,0,sizeof append);
    open_result=7;empty_file=missing_data=load_result=load_null=0;valid=1;
    closes=loads=named=enabled=destroyed=no_parent=fail_redirect=redirects=0;
    retire=1;parent.pid=42;loaded_argv=NULL;loaded_argc=0;
}
int main(void) {
    reset();
    CHECK(spawn_user_path_args_redir("/short.elf",NULL,0,NULL,0,NULL,0)==21);
    CHECK(!created&&enabled==1&&published.pid==21&&published.ppid==42);
    CHECK(!strcmp(published.cmdline,"/short.elf")&&!paths[0]&&!paths[1]);
    char *argv[]={"/args.elf","first","second"};
    for(int live=0;live<2;live++)for(int parentless=0;parentless<2;parentless++) {
        reset();retire=!live;no_parent=parentless;
        CHECK(spawn_user_path_args_redir(argv[0],argv,3,"/out",1,"/err",0)==21);
        CHECK(loaded_argv==argv&&loaded_argc==3&&enabled==1&&!destroyed);
        CHECK((created!=NULL)==live&&published.ppid==(parentless?0:42));
        CHECK(!strcmp(published.cmdline,"/args.elf first second"));
        CHECK(!strcmp(paths[0],"/out")&&!strcmp(paths[1],"/err")&&append[0]==1&&append[1]==0);
    }
    reset();open_result=-1;
    CHECK(spawn_user_path_args_redir("/absent",NULL,0,NULL,0,NULL,0)==-1);
    CHECK(!closes&&!loads&&!created&&!enabled&&!redirects);
    for(int missing=0;missing<2;missing++) {
        reset();empty_file=!missing;missing_data=missing;
        CHECK(spawn_user_path_args_redir("/empty",NULL,0,NULL,0,NULL,0)==-2);
        CHECK(closes==1&&!loads&&!created&&!enabled&&!redirects);
    }
    reset();valid=0;
    CHECK(spawn_user_path_args_redir("/invalid",NULL,0,NULL,0,NULL,0)==-4);
    CHECK(closes==1&&!loads&&!created&&!enabled);
    for(int missing=0;missing<2;missing++) {
        reset();load_result=missing?0:-1;load_null=missing;
        CHECK(spawn_user_path_args_redir("/badload",NULL,0,NULL,0,NULL,0)==-5);
        CHECK(closes==1&&loads==1&&!created&&!enabled&&!named&&!redirects);
    }
    for(int bad=1;bad<=2;bad++) {
        reset();fail_redirect=bad;
        CHECK(spawn_user_path_args_redir("/short.elf",NULL,0,"/out",0,"/err",1)==-6);
        CHECK(closes==1&&loads==1&&destroyed==1&&!created&&!enabled&&redirects==bad);
    }
    char longarg[300];memset(longarg,'a',sizeof longarg-1);longarg[sizeof longarg-1]=0;
    char *large[]={longarg,"unreachable"};
    reset();CHECK(spawn_user_path_args_redir("/args.elf",large,2,NULL,0,NULL,0)==21);
    CHECK(strlen(published.cmdline)==255&&published.cmdline[255]==0);
    for(int i=0;i<255;i++)CHECK(published.cmdline[i]=='a');
    reset();CHECK(spawn_user_path_args_redir(longarg,NULL,0,NULL,0,NULL,0)==21);
    CHECK(strlen(published.cmdline)==255&&published.cmdline[255]==0);
    reset();printf("spawn publication: %u checks, %u failures\n",checks,failures);
    return failures?1:0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    root = parser.parse_args().source_root
    kernel = (root/'kernel/core/kernel.c').read_text()
    code = PREFIX+function(kernel, 'int spawn_user_path_args_redir(')+TESTS
    with tempfile.TemporaryDirectory(prefix='nyx-spawn-publication-') as temp:
        source, binary = Path(temp)/'test.c', Path(temp)/'test'
        source.write_text(code)
        subprocess.run(['gcc', '-std=c11', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                        '-fno-omit-frame-pointer', '-no-pie', str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    main()
