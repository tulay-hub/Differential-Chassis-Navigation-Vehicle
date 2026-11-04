#include "h7_scan_filter_cpp/scan_filter.hpp"
#include <fstream>
#include <iostream>
#include <string>

using h7_scan::Point;
static void require(bool value, const char *message) {
  if (!value) throw std::runtime_error(message);
}
static size_t bin_of(const h7_scan::Filter &f, double angle) {
  return std::min(f.bins()-1,size_t((angle-f.raw_angle_min())/f.increment()));
}
static std::vector<Point> wall(const h7_scan::Filter &f, double x=3.) {
  std::vector<Point> points;
  for (size_t bin=0; bin<f.bins(); ++bin) for (double fraction : {.1,.5,.9}) {
    const double angle=f.raw_angle_min()+(bin+fraction)*f.increment();
    const double center=f.raw_angle_min()+(bin+.5)*f.increment();
    if (std::abs(center)<.59) points.push_back({float(x),float(x*std::tan(angle)),.30f});
  }
  return points;
}
template<class T> static void read(std::istream &s, T &v) {
  s.read(reinterpret_cast<char*>(&v),sizeof(v));
  if (!s) throw std::runtime_error("Truncated offline fixture");
}
template<class T> static void write(std::ostream &s, const T &v) {
  s.write(reinterpret_cast<const char*>(&v),sizeof(v));
}
static int replay(const char *input, const char *output) {
  std::ifstream in(input,std::ios::binary); std::ofstream out(output,std::ios::binary);
  if (!in || !out) throw std::runtime_error("Cannot open offline fixture files");
  h7_scan::Filter filter({}); uint32_t count; read(in,count);
  const uint32_t bins=uint32_t(filter.bins()); write(out,count); write(out,bins);
  write(out,filter.raw_angle_min()); write(out,filter.filtered_angle_min()); write(out,filter.increment());
  uint64_t raw=0,filtered=0,unsupported=0;
  for (uint32_t frame=0; frame<count; ++frame) {
    uint32_t length; read(in,length); if (length>10000000) throw std::runtime_error("Fixture frame too large");
    std::vector<Point> points(length);
    for (auto &p : points) { read(in,p.x); read(in,p.y); read(in,p.z); }
    auto result=filter.process(points);
    for (float value : result.raw) write(out,value);
    for (float value : result.filtered) write(out,value);
    raw+=result.raw_bins; filtered+=result.filtered_bins; unsupported+=result.unsupported_points;
  }
  if (!out) throw std::runtime_error("Cannot write offline results");
  std::cout<<"{\"frames\":"<<count<<",\"raw_bins_total\":"<<raw
           <<",\"filtered_bins_total\":"<<filtered<<",\"unsupported_points\":"<<unsupported<<"}\n";
  return 0;
}
int main(int argc, char **argv) {
  try {
    if (argc==3) return replay(argv[1],argv[2]);
    if (argc!=1) throw std::runtime_error("Usage: scan_filter_regression [input.bin output.bin]");
    h7_scan::Filter filter({});
    auto points=wall(filter); auto plane=filter.process(points);
    require(plane.filtered_bins==plane.raw_bins,"Dense wall lost valid angles");
    double raw_error=0,filtered_error=0;
    for (size_t i=0; i<filter.bins(); ++i) if (std::isfinite(plane.raw[i])) {
      raw_error=std::max(raw_error,std::abs(plane.raw[i]*std::cos(filter.raw_angle_min()+i*filter.increment())-3.));
      filtered_error=std::max(filtered_error,std::abs(plane.filtered[i]*std::cos(filter.filtered_angle_min()+i*filter.increment())-3.));
    }
    require(filtered_error<1e-5 && filtered_error<raw_error,"Bin centering did not preserve a true planar wall");
    points.push_back({1.f,0.f,.30f}); auto spike=filter.process(points);
    require(spike.raw[bin_of(filter,0)]<1.1 && spike.filtered[bin_of(filter,0)]>2.9,"Isolated near spike occluded supported wall");
    points.push_back({1.f,.002f,.30f}); points.push_back({1.f,.020f,.30f});
    for (int i=0; i<20; ++i) points.push_back({4.f,.002f+float(i)*.0001f,.30f});
    auto foreground=filter.process(points);
    require(foreground.filtered[bin_of(filter,.002)]<1.1,"Thin supported foreground lost to dense background");
    require(foreground.multiple_depth_bins>0,"Separated depth surfaces were merged");
    auto isolated=filter.process({{4.f,4.f,.3f}});
    require(isolated.raw_bins==1 && isolated.filtered_bins==0,"Isolated point was not removed");
    require(std::isnan(isolated.filtered[bin_of(filter,3.141592653589793/4)]),"Rejected observation was fabricated as clear space");
    auto empty=filter.process({}); require(empty.filtered_bins==0 && std::isinf(empty.filtered[0]),"Unobserved bins were fabricated");
    auto invalid=filter.process({{1,0,.1f},{1,0,.6f},{std::numeric_limits<float>::quiet_NaN(),0,.3f}});
    require(invalid.raw_bins==0,"Invalid height or coordinate passed projection");
    auto wrap=filter.process({{-1,.001f,.3f},{-1,-.001f,.3f}});
    require(wrap.filtered_bins==2,"Scan seam removed spatially adjacent points");
    auto far=filter.process({{6,0,.3f},{6,.12f,.3f}});
    auto near=filter.process({{1,0,.3f},{1,.12f,.3f}});
    require(far.filtered_bins==2 && near.filtered_bins==0,"Range-adaptive spatial support failed");
    h7_scan::Config disabled; disabled.enabled=false; disabled.center_bins=false;
    h7_scan::Filter bypass(disabled); auto same=bypass.process(points);
    require(same.raw==same.filtered,"Disabled filter changed baseline distances");
    bool refused=false;
    try { auto c=disabled; c.support_radius_max=0; h7_scan::Filter bad(c); }
    catch (const std::invalid_argument &) { refused=true; }
    require(refused,"Invalid filter parameters accepted");
    std::vector<Point> corner;
    for (int i=0; i<=50; ++i) {
      corner.push_back({3.f,-1.f+float(i)*.02f,.3f});
      corner.push_back({3.f+float(i)*.02f,0,.3f});
    }
    auto edge=filter.process(corner);
    require(edge.unsupported_points==0,"Supported wall corner or endpoints were erased");
    require(edge.filtered_bins<=edge.raw_bins,"Filter filled unobserved angular gaps");
    std::cout<<"{\"passed\":true,\"wall_raw_max_error_m\":"<<raw_error
             <<",\"wall_filtered_max_error_m\":"<<filtered_error
             <<",\"checks\":[\"wall_geometry\",\"isolated_spike\",\"thin_foreground\",\"depth_separation\",\"unknown_returns\",\"empty_cloud\",\"height_and_nan\",\"scan_seam\",\"range_adaptation\",\"bypass\",\"parameter_validation\",\"corner_and_gaps\"]}\n";
    return 0;
  } catch (const std::exception &e) { std::cerr<<e.what()<<"\n"; return 1; }
}
