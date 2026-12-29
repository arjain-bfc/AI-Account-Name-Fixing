"""What kind of source a site is, for deciding whether a name it shows is the legal name.

  kind(e)  ->  'state record'       state registrations and licenses, and sites that copy them
               'federal record'     other U.S. government business registers, and sites that copy them
               'FMCSA'              FMCSA, and sites that copy it
               'own website', 'BBB or BuildZoom' (their profiles draw on license and business records), 'other'
               'not used'           never counts for the legal name
  origin(e) -> the source it counts as: sites that copy each other are one source
Sites are matched with their subdomains. The lists come from every site in our saved searches plus each state's own
business register and contractor license site.
"""
STATE = """
sos.alabama.gov arc-sos.state.al.us genconbd.alabama.gov hblb.alabama.gov commerce.alaska.gov azcc.gov azsos.gov roc.az.gov
sos.arkansas.gov ark.org labor.arkansas.gov sos.ca.gov cslb.ca.gov coloradosos.gov sos.state.co.us data.colorado.gov
business.ct.gov service.ct.gov elicense.ct.gov data.ct.gov corp.delaware.gov dlcp.dc.gov dcra.dc.gov sunbiz.org dos.fl.gov
myfloridalicense.com sos.ga.gov ehawaii.gov cca.hawaii.gov sos.idaho.gov sosbiz.idaho.gov dopl.idaho.gov ilsos.gov
idfpr.illinois.gov inbiz.in.gov sos.in.gov sos.iowa.gov dial.iowa.gov data.iowa.gov sos.ks.gov kansas.gov sos.ky.gov sos.la.gov lslbc.louisiana.gov
informe.org egov.maryland.gov dat.maryland.gov labor.maryland.gov sec.state.ma.us lara.michigan.gov
sos.mn.gov sos.state.mn.us dli.mn.gov sos.ms.gov msboc.us sos.mo.gov sosmt.gov sos.nebraska.gov nebraska.gov nvsos.gov
sos.nv.gov nvcontractorsboard.com red.nv.gov sos.nh.gov njportal.com njconsumeraffairs.gov sos.nm.gov sos.state.nm.us rld.nm.gov
dos.ny.gov data.ny.gov sosnc.gov nclbgc.org sos.nd.gov ohiosos.gov sos.ok.gov sos.oregon.gov sos.state.or.us
ccb.state.or.us data.oregon.gov dos.pa.gov data.pa.gov hicsearch.attorneygeneral.gov sos.ri.gov crb.ri.gov sos.sc.gov businessfilings.sc.gov
llr.sc.gov llronline.com sdsos.gov sosenterprise.sd.gov sos.tn.gov tnbear.tn.gov tnsos.gov verify.tn.gov
search.cloud.commerce.tn.gov sos.texas.gov sos.state.tx.us comptroller.texas.gov data.texas.gov cpa.state.tx.us tdlr.texas.gov
corporations.utah.gov businessregistration.utah.gov secure.utah.gov dopl.utah.gov sos.vermont.gov bizfilings.vermont.gov
scc.virginia.gov dpor.virginia.gov sos.wa.gov lni.wa.gov dor.wa.gov data.wa.gov sos.wv.gov dfi.wi.gov dsps.wi.gov sos.wyo.gov
wyobiz.wyo.gov estado.pr.gov
""".split()
STATE_COPIES = """
bizapedia.com opencorporates.com bizprofile.net bisprofiles.com corporationwiki.com b2bhint.com ltddir.com bizset.com
opengovus.com opengovny.com sunbizdaily.com flcompanyregistry.com nycompanyregistry.com
georgiacompanyregistry.com kycompanydir.com ccblookup.com enigma.com
statsnet.co city-data.com
""".split()
FEDERAL = """
sam.gov sba.gov usaspending.gov gsaelibrary.gsa.gov
sam.directory govtribe.com highergov.com govcb.com govconinabox.com acornbids.com
""".split()
FMCSA = """
fmcsa.dot.gov motus.dot.gov movecars.com brokersnapshot.com carrierchk.com otrucking.com dotsearch.io vektortms.com
carriersource.io freightdatawatch.com carshipio.com lanefinder.com roserocket.com bubba.ai dcontrol.com fleetfax.com
truckingdatabase.com truckdispatchexperts.com arktms.com dispatchff.com loadconnect.io carriernetwork.ai
quicktransportsolutions.com findaforwarder.com dot.report haulerdata.com searchcarriers.com truckerpath.com
nativebase.ai newbizbot.ai strivie.io
""".split()
NEVER_OPEN = ('statsnet.co',)                       # its terms bar automated visits: only Google's preview of it is used
NOT_USED = ['zoominfo.com']                          # its names proved unreliable
REGISTRY = tuple(STATE + STATE_COPIES + FEDERAL + FMCSA)


def on(site, hosts):
    return any(site == h or site.endswith('.' + h) for h in hosts)


def kind(e):
    s = str(e['source']).lower()
    if 'fmcsa' in s or on(s, FMCSA):
        return 'FMCSA'
    for name, hosts in (('state record', STATE + STATE_COPIES), ('federal record', FEDERAL), ('BBB or BuildZoom', ['bbb.org', 'buildzoom.com']), ('not used', NOT_USED)):
        if on(s, hosts):
            return name
    social = on(s, ('facebook.com', 'instagram.com', 'linkedin.com', 'x.com', 'twitter.com', 'tiktok.com', 'youtube.com'))
    return 'own website' if e['source_type'] == 'own website' or (e.get('self_published') and not social) else 'other'


def origin(e):
    s = str(e['source'])
    if kind(e) == 'FMCSA':
        return 'FMCSA'
    return 'facebook.com' if s == 'Overture (meta feed)' else s        # Overture's Meta feed is built from Facebook pages
