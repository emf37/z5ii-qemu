#include <glib.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <qemu-plugin.h>
QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;
static uint64_t targets[96]; static int nt;
static uint64_t keep[64]; static int nkeep;
static uint64_t objs[16]; static int nobj;
static FILE *out; static uint64_t hits, logged;
static struct qemu_plugin_register *regs[16][4];
static const char *names[4]={"x0","x1","x2","x30"};
static uint64_t rd(struct qemu_plugin_register *h){
    if(!h) return 0; GByteArray *b=g_byte_array_new(); uint64_t v=0;
    int n=qemu_plugin_read_register(h,b);
    if(n>0&&n<=8&&b->len>=(guint)n) memcpy(&v,b->data,n);
    g_byte_array_free(b,TRUE); return v;
}
static void vcpu_init(qemu_plugin_id_t id, unsigned vcpu){
    if(vcpu>=16) return;
    GArray *r=qemu_plugin_get_registers();
    for(unsigned i=0;i<r->len;i++){
        qemu_plugin_reg_descriptor *d=&g_array_index(r,qemu_plugin_reg_descriptor,i);
        for(int j=0;j<4;j++) if(!strcmp(d->name,names[j])) regs[vcpu][j]=d->handle;
    }
    g_array_free(r,TRUE);
}
static void hit(unsigned vcpu, void *ud){
    uint64_t pc=(uint64_t)(uintptr_t)ud;
    uint64_t v[4]={0};
    if(vcpu<16) for(int j=0;j<4;j++) v[j]=rd(regs[vcpu][j]);
    hits++;
    int want=0;
    for(int i=0;i<nkeep;i++) if(keep[i]==pc){ want=1; break; }
    if(!want){
        for(int i=0;i<nobj;i++){
            if(v[0]==objs[i] || v[0]==objs[i]+0x38){ want=1; break; }
        }
    }
    if(want && logged<500000){
        uint32_t w[8]={0};
        uint32_t z[8]={0};
        GByteArray *b=g_byte_array_new();
        GByteArray *b0=g_byte_array_new();
        if(v[1] >= 0x40000000ULL && v[1] < 0x2000000000ULL &&
           !(v[1] >= 0x50000000ULL && v[1] < 0xA00000000ULL) &&
           qemu_plugin_read_memory_vaddr(v[1], b, sizeof(w)) && b->len>=sizeof(w))
            memcpy(w,b->data,sizeof(w));
        if(v[0] >= 0x40000000ULL && v[0] < 0x2000000000ULL &&
           !(v[0] >= 0x50000000ULL && v[0] < 0xA00000000ULL) &&
           qemu_plugin_read_memory_vaddr(v[0], b0, sizeof(z)) && b0->len>=sizeof(z))
            memcpy(z,b0->data,sizeof(z));
        g_byte_array_free(b,TRUE);
        g_byte_array_free(b0,TRUE);
        logged++;
        fprintf(out,"HIT %"PRIu64" pc=%"PRIx64" vcpu%u x0=%"PRIx64" x1=%"PRIx64" x2=%"PRIx64" x30=%"PRIx64
                " x0m=%08x,%08x,%08x,%08x,%08x,%08x,%08x,%08x"
                " x1m=%08x,%08x,%08x,%08x,%08x,%08x,%08x,%08x\n",
                logged,pc,vcpu,v[0],v[1],v[2],v[3],
                z[0],z[1],z[2],z[3],z[4],z[5],z[6],z[7],
                w[0],w[1],w[2],w[3],w[4],w[5],w[6],w[7]);
        fflush(out);
    }
}
static void tb_trans(qemu_plugin_id_t id, struct qemu_plugin_tb *tb){
    size_t n=qemu_plugin_tb_n_insns(tb);
    for(size_t i=0;i<n;i++){
        struct qemu_plugin_insn *insn=qemu_plugin_tb_get_insn(tb,i);
        uint64_t pc=qemu_plugin_insn_vaddr(insn);
        for(int t=0;t<nt;t++) if(pc==targets[t])
            qemu_plugin_register_vcpu_insn_exec_cb(insn,hit,QEMU_PLUGIN_CB_R_REGS,(void*)(uintptr_t)pc);
    }
}
static void at_exit(qemu_plugin_id_t id, void *p){ fprintf(out,"TOTAL hits=%"PRIu64" logged=%"PRIu64"\n",hits,logged); if(out&&out!=stderr) fclose(out); }
QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id,const qemu_info_t *info,int argc,char **argv){
    const char *path=NULL,*pcs=NULL,*keeps=NULL,*objs_s=NULL;
    for(int i=0;i<argc;i++){
        if(g_str_has_prefix(argv[i],"out=")) path=argv[i]+4;
        else if(g_str_has_prefix(argv[i],"pcs=")) pcs=argv[i]+4;
        else if(g_str_has_prefix(argv[i],"keep=")) keeps=argv[i]+5;
        else if(g_str_has_prefix(argv[i],"objs=")) objs_s=argv[i]+5;
    }
    out=path?fopen(path,"w"):stderr; if(!out) return -1;
    if(pcs){ gchar **v=g_strsplit(pcs,";",-1); for(int i=0;v[i]&&nt<96;i++) if(*v[i]) targets[nt++]=g_ascii_strtoull(v[i],NULL,0); g_strfreev(v); }
    if(keeps){ gchar **v=g_strsplit(keeps,";",-1); for(int i=0;v[i]&&nkeep<64;i++) if(*v[i]) keep[nkeep++]=g_ascii_strtoull(v[i],NULL,0); g_strfreev(v); }
    if(objs_s){ gchar **v=g_strsplit(objs_s,";",-1); for(int i=0;v[i]&&nobj<16;i++) if(*v[i]) objs[nobj++]=g_ascii_strtoull(v[i],NULL,0); g_strfreev(v); }
    qemu_plugin_register_vcpu_init_cb(id,vcpu_init);
    qemu_plugin_register_vcpu_tb_trans_cb(id,tb_trans);
    qemu_plugin_register_atexit_cb(id,at_exit,NULL);
    return 0;
}
